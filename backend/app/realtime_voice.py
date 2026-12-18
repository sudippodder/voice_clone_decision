import asyncio
import base64
import inspect
import io
import json
import re
import time
from typing import AsyncGenerator, Callable, Any
import httpx
import websockets
from fastapi import WebSocket, WebSocketDisconnect
from openai import OpenAI, AsyncOpenAI

from .config import settings
from .db import SessionLocal
from .models import Client, Conversation, Message, Memory, ExecutiveProfile
from .security import verify_admin_key, check_rate_limit, check_daily_spend_budget
from .decision_workflow import (
    retrieve_node,
    greeting_node,
    insufficient_evidence_node,
    sanitize_response_node,
    RESPONSE_MODES,
    DIRECTNESS_GUIDELINES,
)
from .services import transcribe_audio, synthesize_voice
from .storage import save_audio_file, save_pcm_as_wav, update_conversation_metadata
from .token_tracking import calculate_cost

_ASYNC_LLM_CLIENT: AsyncOpenAI | None = None
_ASYNC_LLM_CLIENT_DIRECT: AsyncOpenAI | None = None
_FORCE_DIRECT_LLM_HTTP: bool = False


def _get_async_llm_client(direct: bool = False) -> AsyncOpenAI:
    global _ASYNC_LLM_CLIENT, _ASYNC_LLM_CLIENT_DIRECT
    if direct:
        if _ASYNC_LLM_CLIENT_DIRECT is None:
            _ASYNC_LLM_CLIENT_DIRECT = AsyncOpenAI(
                api_key=settings.openai_api_key,
                base_url=settings.openai_base_url,
                http_client=httpx.AsyncClient(trust_env=False, timeout=60.0),
            )
        return _ASYNC_LLM_CLIENT_DIRECT
    if _ASYNC_LLM_CLIENT is None:
        _ASYNC_LLM_CLIENT = AsyncOpenAI(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
            http_client=httpx.AsyncClient(timeout=60.0),
        )
    return _ASYNC_LLM_CLIENT


def analyze_latency_reasons(perf: dict[str, Any], prompt_tokens: int = 0) -> dict[str, Any]:
    """Builds a human-readable diagnostic summary explaining how long fetching took and why."""
    stt_ms = float(perf.get("stt_ms", 0) or 0)
    db_load_ms = float(perf.get("db_load_ms", 0) or 0)
    retrieval_ms = float(perf.get("retrieval_total_ms", 0) or 0)
    embedding_ms = float(perf.get("embedding_ms", 0) or 0)
    vector_db_ms = float(perf.get("vector_db_load_ms", 0) or 0) + float(perf.get("vector_scoring_ms", 0) or 0)
    graph_ms = float(perf.get("graph_ms", 0) or 0)
    sql_ms = float(perf.get("sql_ms", 0) or 0)
    llm_ttft_ms = float(perf.get("llm_ttft_ms", 0) or 0)
    llm_total_ms = float(perf.get("llm_total_ms", 0) or 0)
    tts_first_ms = float(perf.get("tts_first_audio_ms", 0) or 0)
    first_result_ms = float(perf.get("first_result_ms", 0) or 0)
    total_turn_ms = float(perf.get("total_turn_ms", 0) or 0)
    total_fetch_ms = round(stt_ms + first_result_ms, 1)

    reasons: list[str] = []
    if perf.get("proxy_retry"):
        reasons.append("Network proxy connection failed and fell back to direct HTTP connection.")
    if stt_ms >= 800:
        reasons.append(f"Audio transcription (OpenAI Whisper) took {round(stt_ms)}ms to convert speech to text.")
    if embedding_ms >= 600:
        reasons.append(f"OpenAI Embeddings API took {round(embedding_ms)}ms to vectorize your query.")
    if vector_db_ms >= 250:
        chunks = perf.get("chunks_scanned", 0)
        reasons.append(f"Knowledge vector scan took {round(vector_db_ms)}ms across {chunks} stored chunks.")
    if graph_ms >= 400:
        reasons.append(f"Neo4j Knowledge Graph query took {round(graph_ms)}ms.")
    if sql_ms >= 250:
        reasons.append(f"PostgreSQL relational record lookup took {round(sql_ms)}ms.")
    if db_load_ms >= 250:
        reasons.append(f"Loading conversation history & saving turn in PostgreSQL took {round(db_load_ms)}ms.")
    if llm_ttft_ms >= 1000:
        tok_note = f" ({prompt_tokens:,} prompt tokens)" if prompt_tokens > 0 else ""
        reasons.append(f"AI model ({perf.get('model', settings.llm_model)}) took {round(llm_ttft_ms)}ms to generate the first words{tok_note}.")
    if tts_first_ms >= 800:
        reasons.append(f"ElevenLabs voice synthesis took {round(tts_first_ms)}ms to return first audio.")

    stages = {
        "Speech-to-Text (Whisper)": stt_ms,
        "Query Embedding API": embedding_ms,
        "Knowledge Base Scan": vector_db_ms,
        "Graph DB (Neo4j)": graph_ms,
        "SQL Records Lookup": sql_ms + db_load_ms,
        "AI Model First Token": llm_ttft_ms,
        "Voice Synthesis (TTS)": tts_first_ms,
    }
    bottleneck_stage = max(stages.items(), key=lambda kv: kv[1])[0] if any(stages.values()) else "None"
    max_stage_ms = max(stages.values()) if stages else 0.0

    is_slow = bool(total_fetch_ms >= 2000 or max_stage_ms >= 1200 or perf.get("proxy_retry"))
    if not reasons:
        if is_slow:
            reasons.append(f"Combined network/API round-trips totaled {round(total_fetch_ms)}ms (slowest step: {bottleneck_stage}).")
        else:
            fast_note = " (cache hit)" if perf.get("embed_cache_hit") or perf.get("chunk_cache_hit") else ""
            reasons.append(f"Fast fetch{fast_note}: Database search took {round(retrieval_ms)}ms and AI started responding in {round(total_fetch_ms)}ms.")

    return {
        "stt_ms": round(stt_ms, 1),
        "db_load_ms": round(db_load_ms, 1),
        "retrieval_total_ms": round(retrieval_ms, 1),
        "embedding_ms": round(embedding_ms, 1),
        "vector_db_ms": round(vector_db_ms, 1),
        "graph_ms": round(graph_ms, 1),
        "sql_ms": round(sql_ms, 1),
        "llm_ttft_ms": round(llm_ttft_ms, 1),
        "llm_total_ms": round(llm_total_ms, 1),
        "tts_first_audio_ms": round(tts_first_ms, 1),
        "first_result_ms": round(first_result_ms, 1),
        "total_fetch_ms": round(total_fetch_ms, 1),
        "total_turn_ms": round(total_turn_ms, 1),
        "chunks_scanned": perf.get("chunks_scanned", 0),
        "embed_cache_hit": bool(perf.get("embed_cache_hit", False)),
        "chunk_cache_hit": bool(perf.get("chunk_cache_hit", False)),
        "fast_path": perf.get("fast_path"),
        "is_slow": is_slow,
        "bottleneck_stage": bottleneck_stage,
        "reasons": reasons,
    }


async def stream_decision_clauses(
    client_id: int,
    client: Any,
    profile: Any,
    memories: list,
    history: list,
    user_text: str,
    usage_tracker: dict[str, Any] | None = None,
    perf_tracker: dict[str, Any] | None = None,
    on_retrieval_done: Callable[[dict[str, Any]], Any] | None = None,
) -> AsyncGenerator[str, None]:
    """Asynchronously streams decision sentences strictly grounded in client database evidence.
    Yields full sentences/clauses as soon as they are generated to enable sub-second voice synthesis.
    """
    state = {
        "client_id": client_id,
        "client": client,
        "profile": profile,
        "memories": memories,
        "history": history,
        "user_text": user_text,
    }

    # Step 1: Database retrieval & evidence evaluation (runs in worker thread so event loop remains responsive)
    retrieved = await asyncio.to_thread(retrieve_node, state)
    state.update(retrieved)
    rmeta = retrieved.get("retrieval_metrics") or {}
    if perf_tracker is not None:
        perf_tracker.update({
            "retrieval_total_ms": rmeta.get("retrieval_total_ms", 0.0),
            "embedding_ms": rmeta.get("embedding_ms", 0.0),
            "vector_ms": rmeta.get("vector_ms", 0.0),
            "vector_db_load_ms": rmeta.get("db_load_ms", 0.0),
            "vector_scoring_ms": rmeta.get("scoring_ms", 0.0),
            "graph_ms": rmeta.get("graph_ms", 0.0),
            "sql_ms": rmeta.get("sql_ms", 0.0),
            "chunks_scanned": rmeta.get("chunks_scanned", 0),
            "embed_cache_hit": rmeta.get("embed_cache_hit", False),
            "chunk_cache_hit": rmeta.get("chunk_cache_hit", False),
            "proxy_retry": rmeta.get("proxy_retry", False),
            "fast_path": rmeta.get("fast_path"),
        })
    if on_retrieval_done is not None:
        try:
            maybe_coro = on_retrieval_done(rmeta)
            if inspect.isawaitable(maybe_coro):
                await maybe_coro
        except Exception:
            pass

    # Fast-path 1: Pure greeting
    if state.get("is_pure_greeting", False):
        if usage_tracker is not None:
            usage_tracker.update({
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "model": "rule_based_greeting",
            })
        greeting_text = greeting_node(state)["response"]
        yield greeting_text
        return

    # Fast-path 2: Insufficient database evidence
    if not state.get("has_sufficient_evidence", False):
        if usage_tracker is not None:
            usage_tracker.update({
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "model": "rule_based_refusal",
            })
        refusal_text = insufficient_evidence_node(state)["response"]
        yield refusal_text
        return

    # Step 2: Assemble strict decision engine prompt
    mode_key = (getattr(profile, "response_length", None) or "short").lower()
    if mode_key not in RESPONSE_MODES:
        mode_key = "short"
    mode_config = RESPONSE_MODES[mode_key]

    directness_key = (getattr(profile, "default_directness", None) or "balanced").lower()
    directness_instruction = DIRECTNESS_GUIDELINES.get(directness_key, DIRECTNESS_GUIDELINES["balanced"])
    tone = getattr(profile, "default_tone", None) or "professional"

    # Format database evidence
    vector_items = state.get("vector_memories", [])
    if vector_items:
        vector_text = "\n".join(
            f"- [Doc: {item['source']} (Relevance: {item['similarity']})]: {item['content']}"
            for item in vector_items
        )
    else:
        vector_text = "None."

    record_items = state.get("profile_records", [])
    if record_items:
        record_text = "\n".join(
            f"- [{r['type'].upper()}]: {r['title']} -> {r['details']}"
            for r in record_items
        )
    else:
        record_text = "None."

    graph_items = state.get("graph_memories", [])
    graph_text = "\n".join(graph_items) if graph_items else "None."

    memory_items = state.get("memories", [])[: settings.max_prompt_memories]
    if memory_items:
        memory_text = "\n".join(
            f"- [{m.category}] {m.title}: {(m.content or '')[:600]}" for m in memory_items
        )
    else:
        memory_text = "None."

    situation_items = state.get("situation_guidelines", [])
    situation_text = "\n".join(situation_items) if situation_items else "None."

    system_prompt = f"""You are the Digital Executive Decision Intelligence Agent for {client.executive_name}.
You are a voice agent. Speak cleanly, directly, and naturally. Ground every answer strictly in {client.executive_name}'s database.

=======================================================
MANDATORY OPERATING RULES:
=======================================================
1. DATABASE IS THE EXCLUSIVE SOURCE OF TRUTH:
   Use ONLY the verified database records, profile policies, and document chunks provided below.
   NEVER use general world knowledge, training assumptions, or unverified opinions.
   NEVER fabricate policies, commitments, or precedents.

2. RETURN ONLY THE DIRECT SPOKEN ANSWER:
   - Output ONLY the direct answer/statement itself in clean spoken language.
   - NEVER output structural labels or headers like "Decision:", "Evidence:", "Reason:", "Caveat:", "Next step:", or "Source:".
   - NEVER read out document filenames, page numbers, or Q&A IDs (e.g. do NOT say "ExecutiveMind_General_Communication_QA_Part_1.docx.pdf" or "Q007").
   - If the database contains an exact answer for the user's inquiry (such as in an approved Q&A document or policy statement), deliver ONLY that exact answer directly (e.g. "I am functioning normally and ready to assist.").

3. CONVERSATIONAL QUERY UNDERSTANDING:
   - Interpret user inquiries naturally: users frequently refer to documented business cases, experiments, initiatives, and operational examples using conversational terms like "study", "case", "example", "analysis", "project", "scenario", or "story".
   - For example, questions about "sales study", "sales case", or "sales example" refer to the documented CRM lead-classification example and sales team judgement tracking.
   - Ground your answer in the relevant documented facts, principles, and outcomes without refusing simply because of informal user phrasing.

4. ZERO CONVERSATIONAL FILLER:
   - NO pleasantries or filler ("Certainly!", "I would be delighted to help", "Thanks for asking").
   - NO AI disclaimers ("As an AI representation...", "According to the documents provided...").

5. {mode_config["instruction"]}
   Tone: {tone}.
   Directness: {directness_instruction}

6. INSUFFICIENT EVIDENCE:
   Only if the provided database records contain NO relevant information, records, policies, or documented examples related to the inquiry, respond EXACTLY:
   "I cannot determine this from {client.executive_name}'s saved information. No relevant approved policy or decision record was found in the database."
   If relevant documented examples or operational principles exist in the evidence, answer directly rather than refusing.

7. GOVERNANCE & ESCALATION:
   If a question involves financial, legal, or personnel commitments exceeding recorded authority, state the decision limit in one sentence and escalate to {client.executive_name}.

=======================================================
EXECUTIVE DECISION PRINCIPLES & GOVERNANCE RULES
=======================================================
Executive: {client.executive_name} ({client.company or 'Enterprise'})
Decision Approach: {profile.decision_making}
Decision Principles: {profile.decision_principles}
Agent Rules: {profile.agent_rules}

=======================================================
APPROVED DATABASE EVIDENCE (SOURCE OF TRUTH)
=======================================================
[VERIFIED PROFILE RECORDS & PRECEDENTS]
{record_text}

[RETRIEVED DOCUMENT CHUNKS (pgvector)]
{vector_text}

[KNOWLEDGE GRAPH RELATIONS]
{graph_text}

[VERIFIED MEMORIES]
{memory_text}

[COMMUNICATION SITUATION GUIDELINES]
{situation_text}
"""

    global _FORCE_DIRECT_LLM_HTTP
    if not settings.openai_api_key:
        yield f"System error: OPENAI_API_KEY is not configured for {client.executive_name}."
        return

    llm = _get_async_llm_client(direct=_FORCE_DIRECT_LLM_HTTP)
    messages = [{"role": "system", "content": system_prompt}]

    for item in history[-6:]:
        role = item.get("role")
        text = (item.get("text") or "").strip()
        if role in ("user", "assistant"):
            # Do not let prior fallback refusal messages anchor the model if evidence is now available
            if role == "assistant" and "cannot determine" in text.lower() and state.get("has_sufficient_evidence"):
                continue
            # Avoid duplicate trailing user query
            if role == "user" and text.lower() == user_text.strip().lower():
                continue
            messages.append({"role": role, "content": text})

    messages.append({"role": "user", "content": user_text})

    model_name = settings.llm_model.lower()
    is_reasoning_model = any(k in model_name for k in ["o1", "o3", "gpt-5"])

    # Calculate token budget:
    base_output_tokens = mode_config["max_tokens"]
    effective_max_tokens = (base_output_tokens + 800) if is_reasoning_model else base_output_tokens

    call_kwargs: dict[str, Any] = {
        "model": settings.llm_model,
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if is_reasoning_model:
        call_kwargs["max_completion_tokens"] = effective_max_tokens
        call_kwargs["reasoning_effort"] = "low"
    else:
        call_kwargs["max_tokens"] = effective_max_tokens
        call_kwargs["temperature"] = 0.1

    t_llm_start = time.perf_counter()
    try:
        response_stream = await llm.chat.completions.create(**call_kwargs)
    except Exception as e:
        err_str = str(e).lower()
        if "401" in err_str or "api_key" in err_str or "incorrect api key" in err_str or "invalid-argument" in err_str:
            clean_err = f"System Error: The configured AI API key is invalid or unauthorized ({settings.openai_base_url}). Please verify your API key in .env."
            print(f"[LLM Auth Error] {clean_err}")
            yield clean_err
            return
        elif "429" in err_str or "insufficient_quota" in err_str or "quota" in err_str:
            clean_err = "System Error: AI account quota or credit limit exhausted. Please check your billing dashboard."
            print(f"[LLM Quota Error] {clean_err}")
            yield clean_err
            return
        elif "connect" in err_str and not _FORCE_DIRECT_LLM_HTTP:
            # Fallback in case of dead environment proxy
            if perf_tracker is not None:
                perf_tracker["proxy_retry"] = True
            try:
                direct_llm = _get_async_llm_client(direct=True)
                response_stream = await direct_llm.chat.completions.create(**call_kwargs)
                _FORCE_DIRECT_LLM_HTTP = True
            except Exception as direct_err:
                clean_err = f"System Error: Could not connect to AI service at {settings.openai_base_url}."
                print(f"[LLM Connection Error] {direct_err}")
                yield clean_err
                return
        else:
            try:
                fallback_kwargs: dict[str, Any] = {
                    "model": settings.llm_model,
                    "messages": messages,
                    "stream": True,
                }
                if "stream_options" not in err_str:
                    fallback_kwargs["stream_options"] = {"include_usage": True}
                if "max_tokens" in err_str:
                    fallback_kwargs["max_completion_tokens"] = effective_max_tokens
                else:
                    fallback_kwargs["max_tokens"] = effective_max_tokens
                response_stream = await llm.chat.completions.create(**fallback_kwargs)
            except Exception as fb_err:
                clean_err = f"System Error: AI model request failed ({settings.llm_model}): {fb_err}"
                print(f"[LLM Model Error] {clean_err}")
                yield clean_err
                return

    # Accumulate tokens and yield completed sentences/clauses as soon as ready
    buffer = ""
    is_first_sentence = True
    got_first_delta = False

    async for chunk in response_stream:
        # Check for usage info (OpenAI emits usage on the final chunk when include_usage=True)
        if getattr(chunk, "usage", None) is not None and usage_tracker is not None:
            u = chunk.usage
            p_tok = getattr(u, "prompt_tokens", 0) or 0
            c_tok = getattr(u, "completion_tokens", 0) or 0
            t_tok = getattr(u, "total_tokens", 0) or (p_tok + c_tok)
            usage_tracker["prompt_tokens"] = p_tok
            usage_tracker["completion_tokens"] = c_tok
            usage_tracker["total_tokens"] = t_tok
            usage_tracker["model"] = getattr(chunk, "model", settings.llm_model) or settings.llm_model

        if not chunk.choices or len(chunk.choices) == 0:
            continue
        delta = chunk.choices[0].delta.content or ""
        if not delta:
            continue
        if not got_first_delta:
            got_first_delta = True
            if perf_tracker is not None:
                perf_tracker["llm_ttft_ms"] = round((time.perf_counter() - t_llm_start) * 1000, 1)
                perf_tracker["model"] = settings.llm_model
        buffer += delta

        # Check for natural sentence or grammatical clause boundaries:
        # Match terminal punctuation (.?!;\n) or natural clause punctuation (,;:) when length >= 45
        match = re.search(r"^(.*?[\.\?!;\n])(?:\s+|$)(.*)$", buffer, re.DOTALL)
        if not match and len(buffer) >= 45:
            match = re.search(r"^(.*?[,;:])\s+(.*)$", buffer, re.DOTALL)

        if match and len(match.group(1).strip()) > 5:
            clause = match.group(1).strip()
            buffer = match.group(2).strip()
            clause = re.sub(r"^(decision|direct answer|answer|response)\s*:\s*", "", clause, flags=re.IGNORECASE).strip()
            if is_first_sentence and clause:
                clause = clause[0].upper() + clause[1:]
            is_first_sentence = False
            if clause:
                yield clause

    if buffer.strip():
        clause = sanitize_response_node({"response": buffer.strip()})["response"]
        if clause:
            yield clause

    if perf_tracker is not None:
        perf_tracker["llm_total_ms"] = round((time.perf_counter() - t_llm_start) * 1000, 1)
        if not got_first_delta:
            perf_tracker["llm_ttft_ms"] = perf_tracker["llm_total_ms"]

    # If usage was not returned by stream, compute safe approximation
    if usage_tracker is not None and usage_tracker.get("total_tokens", 0) == 0:
        est_p = max(1, sum(len(str(m.get("content", ""))) for m in messages) // 4)
        est_c = max(1, len(buffer) // 4)
        usage_tracker["prompt_tokens"] = est_p
        usage_tracker["completion_tokens"] = est_c
        usage_tracker["total_tokens"] = est_p + est_c
        usage_tracker["model"] = settings.llm_model
        usage_tracker["estimated"] = True


async def stream_elevenlabs_tts(
    voice_id: str,
    text_generator: AsyncGenerator[str, None],
    on_audio_chunk: Callable[[str, str, int], Any],
):
    """Pipes text stream into ElevenLabs WebSocket Streaming API and yields base64 raw PCM audio chunks.
    Raw PCM (pcm_24000) avoids browser MP3 chunk decoding artifacts and ensures seamless playback.
    """
    if not settings.elevenlabs_api_key or not voice_id:
        return

    uri = (
        f"wss://api.elevenlabs.io/v1/text-to-speech/{voice_id}/stream-input"
        f"?model_id={settings.elevenlabs_model_id}&output_format=pcm_24000"
    )

    headers = {"xi-api-key": settings.elevenlabs_api_key}
    connect_kwargs: dict[str, Any] = {"open_timeout": 8}

    # Compatibility for websockets library version parameter naming
    sig = inspect.signature(websockets.connect)
    if "additional_headers" in sig.parameters:
        connect_kwargs["additional_headers"] = headers
    elif "extra_headers" in sig.parameters:
        connect_kwargs["extra_headers"] = headers

    try:
        async with websockets.connect(uri, **connect_kwargs) as ws:
            # 1. Handshake with voice settings
            bos = {
                "text": " ",
                "voice_settings": {
                    "stability": 0.5,
                    "similarity_boost": 0.85,
                },
                "xi_api_key": settings.elevenlabs_api_key,
            }
            await ws.send(json.dumps(bos))

            # Producer task: Stream text into ElevenLabs WebSocket
            async def send_text():
                try:
                    async for sentence in text_generator:
                        if sentence:
                            payload = {
                                "text": sentence + " ",
                                "try_trigger_generation": True,
                            }
                            await ws.send(json.dumps(payload))
                    # End of stream (EOS)
                    await ws.send(json.dumps({"text": ""}))
                except Exception as send_err:
                    clean_err = str(send_err).encode("ascii", "replace").decode("ascii")
                    print(f"Error streaming text to ElevenLabs: {clean_err}")

            # Consumer task: Read raw PCM audio chunks from ElevenLabs WebSocket
            async def receive_audio():
                try:
                    async for message in ws:
                        if isinstance(message, str):
                            data = json.loads(message)
                            audio_b64 = data.get("audio")
                            if audio_b64:
                                await on_audio_chunk(audio_b64, "audio/pcm", 24000)
                            if data.get("isFinal"):
                                break
                except Exception as recv_err:
                    clean_err = str(recv_err).encode("ascii", "replace").decode("ascii")
                    print(f"Error receiving audio from ElevenLabs: {clean_err}")

            await asyncio.gather(send_text(), receive_audio())

    except Exception as exc:
        clean_exc = str(exc).encode("ascii", "replace").decode("ascii")
        print(f"ElevenLabs WebSocket streaming exception: {clean_exc}")
        raise


async def handle_realtime_voice_websocket(websocket: WebSocket, client_id: int):
    """Main WebSocket handler for real-time voice sessions."""
    admin_key = websocket.query_params.get("admin_key") or websocket.headers.get("x-admin-key")
    if not verify_admin_key(admin_key):
        print(f"[WebSocket] Rejected unauthorized connection for client_id={client_id}")
        await websocket.close(code=1008, reason="Unauthorized")
        return

    client_ip = (
        websocket.headers.get("x-forwarded-for", "").split(",")[0].strip()
        or (websocket.client.host if websocket.client else "unknown")
    )

    await websocket.accept()
    print(f"[WebSocket] Accepted connection for client_id={client_id} from {client_ip}")

    db = SessionLocal()
    executive_name = f"Executive #{client_id}"
    voice_id = ""
    is_authorized = False

    try:
        c = db.get(Client, client_id)
        if not c:
            print(f"[WebSocket] Client {client_id} not found in database. Closing.")
            await websocket.send_json({"type": "error", "message": "Client not found in database"})
            await websocket.close(code=1000)
            return

        executive_name = c.executive_name
        p = c.profile
        if p:
            voice_id = (p.voice_id or "").strip()
            is_authorized = bool(p.voice_authorized)

        # Fallback to active VoiceClone table record if profile voice_id is unset
        if not voice_id:
            from .models import VoiceClone
            active_vc = db.query(VoiceClone).filter_by(client_id=client_id, is_active=True).first()
            if active_vc and active_vc.voice_id:
                voice_id = active_vc.voice_id.strip()
                is_authorized = True

        # If a voice_id is configured and ElevenLabs key exists, authorize it
        if voice_id and settings.elevenlabs_api_key:
            is_authorized = True

        print(f"[WebSocket] Client {client_id} ({executive_name}) session active (voice_id='{voice_id}', authorized={is_authorized})")
    except Exception as db_err:
        import traceback
        traceback.print_exc()
        print(f"[WebSocket] Error querying client {client_id}: {db_err}")
    finally:
        db.close()

    # Initial session handshake - ALWAYS keep connection open!
    await websocket.send_json({
        "type": "session_started",
        "client_id": client_id,
        "executive_name": executive_name,
        "voice_id": voice_id,
        "voice_authorized": is_authorized,
    })

    if not is_authorized or not voice_id:
        print(f"[WebSocket] Note: Client {client_id} voice not fully configured. Spoken output will be silent until selected in Settings.")
        await websocket.send_json({
            "type": "warning",
            "message": f"Voice twin is not yet configured for {executive_name}. Real-time transcription and reasoning are active; speech synthesis will activate once a voice is selected in Settings > Voice.",
        })

    active_turn_task: asyncio.Task | None = None
    current_conversation_id: int | None = None

    async def run_turn(
        user_query: str,
        conv_id: int | None,
        user_audio_bytes: bytes | None = None,
        user_audio_ext: str = "webm",
        stt_ms: float = 0.0,
    ):
        nonlocal current_conversation_id
        t_turn_start = time.perf_counter()
        session_db = SessionLocal()
        try:
            budget_ok, today_spend = check_daily_spend_budget(session_db)
            if not budget_ok:
                await websocket.send_json({
                    "type": "error",
                    "message": (
                        f"Daily AI spend safeguard reached (${today_spend:.2f} / "
                        f"${settings.max_daily_ai_spend_usd:.2f}). Adjust MAX_DAILY_AI_SPEND_USD to resume."
                    ),
                })
                return

            client_obj = session_db.get(Client, client_id)
            if not client_obj:
                await websocket.send_json({"type": "error", "message": "Client not found in database."})
                return
            profile_obj = client_obj.profile
            executive_name = client_obj.executive_name

            conversation = session_db.get(Conversation, conv_id) if conv_id else None
            if conversation is None or conversation.client_id != client_id:
                conversation = Conversation(client_id=client_id, channel="voice_realtime")
                session_db.add(conversation)
                session_db.commit()
                session_db.refresh(conversation)

            current_conversation_id = conversation.id

            # Save user message & optional voice audio
            user_msg = Message(conversation_id=conversation.id, role="user", text=user_query)
            session_db.add(user_msg)
            session_db.commit()
            session_db.refresh(user_msg)

            if user_audio_bytes:
                user_url, user_dur = save_audio_file(
                    client_id=client_id,
                    conv_id=conversation.id,
                    msg_id=user_msg.id,
                    role="user",
                    audio_bytes=user_audio_bytes,
                    extension=user_audio_ext,
                )
                user_msg.audio_url = user_url
                user_msg.audio_duration = user_dur
                user_msg.audio_mime = f"audio/{user_audio_ext}"
                session_db.commit()

            # Load recent history window (only last 8 turns needed for prompt context)
            previous_desc = session_db.query(Message).filter(
                Message.conversation_id == conversation.id,
                Message.id != user_msg.id
            ).order_by(Message.id.desc()).limit(8).all()
            previous = list(reversed(previous_desc))
            history_list = [{"role": m.role, "text": m.text} for m in previous]
            memories_list = (
                session_db.query(Memory)
                .filter(Memory.client_id == client_id)
                .order_by(Memory.id.desc())
                .limit(settings.max_prompt_memories)
                .all()
            )
            db_load_ms = round((time.perf_counter() - t_turn_start) * 1000, 1)

            # Notify client of thinking state
            await websocket.send_json({
                "type": "agent_thinking",
                "conversation_id": current_conversation_id,
                "user_query": user_query,
            })

            accumulated_clauses: list[str] = []
            audio_synthesized = False
            collected_pcm_chunks: list[bytes] = []
            clause_queue: asyncio.Queue[str | None] = asyncio.Queue()
            usage_tracker: dict[str, Any] = {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "model": settings.llm_model,
                "cost_usd": 0.0,
            }
            perf_tracker: dict[str, Any] = {
                "stt_ms": stt_ms,
                "db_load_ms": db_load_ms,
                "retrieval_total_ms": 0.0,
                "embedding_ms": 0.0,
                "vector_db_load_ms": 0.0,
                "vector_scoring_ms": 0.0,
                "graph_ms": 0.0,
                "sql_ms": 0.0,
                "llm_ttft_ms": 0.0,
                "llm_total_ms": 0.0,
                "tts_first_audio_ms": 0.0,
                "first_result_ms": 0.0,
                "total_turn_ms": 0.0,
                "model": settings.llm_model,
            }
            first_clause_sent_at: float | None = None
            first_audio_received = False

            async def on_retrieval_done(rmeta: dict[str, Any]):
                await websocket.send_json({
                    "type": "retrieval_status",
                    "conversation_id": current_conversation_id,
                    "retrieval_total_ms": rmeta.get("retrieval_total_ms", 0.0),
                    "embedding_ms": rmeta.get("embedding_ms", 0.0),
                    "chunks_scanned": rmeta.get("chunks_scanned", 0),
                    "embed_cache_hit": bool(rmeta.get("embed_cache_hit", False)),
                    "chunk_cache_hit": bool(rmeta.get("chunk_cache_hit", False)),
                    "fast_path": rmeta.get("fast_path"),
                })

            async def generate_clauses_task():
                nonlocal first_clause_sent_at
                try:
                    async for clause in stream_decision_clauses(
                        client_id,
                        client_obj,
                        profile_obj,
                        memories_list,
                        history_list,
                        user_query,
                        usage_tracker=usage_tracker,
                        perf_tracker=perf_tracker,
                        on_retrieval_done=on_retrieval_done,
                    ):
                        if clause:
                            if first_clause_sent_at is None:
                                first_clause_sent_at = time.perf_counter()
                                perf_tracker["first_result_ms"] = round((first_clause_sent_at - t_turn_start) * 1000, 1)
                            accumulated_clauses.append(clause)
                            await websocket.send_json({
                                "type": "agent_text_chunk",
                                "text": clause,
                                "conversation_id": current_conversation_id,
                            })
                            await clause_queue.put(clause)
                except Exception as gen_err:
                    clean_err = str(gen_err).encode("ascii", "replace").decode("ascii")
                    print(f"[Decision Engine Error] Error streaming decision clauses: {clean_err}")
                    if "401" in clean_err or "api_key" in clean_err.lower() or "incorrect api key" in clean_err.lower() or "invalid" in clean_err.lower():
                        err_msg = f"System Error: The configured AI API key is invalid or unauthorized ({settings.openai_base_url}). Please verify your API key in .env."
                    elif "429" in clean_err or "quota" in clean_err.lower():
                        err_msg = "System Error: AI account quota or credit limit exhausted. Please check your billing dashboard."
                    else:
                        err_msg = f"System Error: AI model stream failed: {clean_err[:120]}"
                    if first_clause_sent_at is None:
                        first_clause_sent_at = time.perf_counter()
                        perf_tracker["first_result_ms"] = round((first_clause_sent_at - t_turn_start) * 1000, 1)
                    accumulated_clauses.append(err_msg)
                    await websocket.send_json({
                        "type": "agent_text_chunk",
                        "text": err_msg,
                        "conversation_id": current_conversation_id,
                    })
                    await clause_queue.put(err_msg)
                finally:
                    await clause_queue.put(None)

            async def text_iterator():
                while True:
                    item = await clause_queue.get()
                    if item is None:
                        break
                    yield item

            async def audio_chunk_consumer(audio_b64: str, mime: str, sample_rate: int):
                nonlocal first_audio_received
                if not first_audio_received:
                    first_audio_received = True
                    ref_t = first_clause_sent_at if first_clause_sent_at is not None else t_turn_start
                    perf_tracker["tts_first_audio_ms"] = round((time.perf_counter() - ref_t) * 1000, 1)
                if mime == "audio/pcm":
                    try:
                        collected_pcm_chunks.append(base64.b64decode(audio_b64))
                    except Exception:
                        pass
                await websocket.send_json({
                    "type": "audio_chunk",
                    "audio_base64": audio_b64,
                    "mime_type": mime,
                    "sample_rate": sample_rate,
                    "conversation_id": current_conversation_id,
                })

            async def tts_streaming_task():
                nonlocal audio_synthesized
                if not voice_id:
                    async for _ in text_iterator():
                        pass
                    return
                try:
                    await stream_elevenlabs_tts(voice_id, text_iterator(), audio_chunk_consumer)
                    audio_synthesized = True
                except asyncio.CancelledError:
                    raise
                except Exception as tts_err:
                    clean_err = str(tts_err).encode("ascii", "replace").decode("ascii")
                    print(f"Streaming TTS error, falling back to batch synthesis: {clean_err}")

            # Run LLM clause generation and TTS streaming in parallel
            await asyncio.gather(generate_clauses_task(), tts_streaming_task())

            if not accumulated_clauses:
                fallback_text = (
                    f"I am the digital representative for {executive_name}. "
                    "Based on our saved database records, please clarify your question."
                )
                accumulated_clauses.append(fallback_text)
                await websocket.send_json({
                    "type": "agent_text_chunk",
                    "text": fallback_text,
                    "conversation_id": current_conversation_id,
                })

            final_response_text = " ".join(accumulated_clauses).strip()
            assistant_audio_url = None

            # Calculate turn cost and log to stdout for server monitoring & PM2 logs
            turn_cost = calculate_cost(
                usage_tracker.get("prompt_tokens", 0),
                usage_tracker.get("completion_tokens", 0),
                usage_tracker.get("model", settings.llm_model),
            )
            usage_tracker["cost_usd"] = turn_cost
            print(
                f"[Token Usage] Client={client_id} Conv={current_conversation_id} | "
                f"Model={usage_tracker.get('model')} | Prompt={usage_tracker.get('prompt_tokens')} "
                f"Completion={usage_tracker.get('completion_tokens')} Total={usage_tracker.get('total_tokens')} | "
                f"EstCost=${turn_cost:.5f}"
            )

            # Save assistant response & cloned voice audio
            if final_response_text:
                assistant_msg = Message(
                    conversation_id=current_conversation_id,
                    role="assistant",
                    text=final_response_text,
                    prompt_tokens=usage_tracker.get("prompt_tokens", 0),
                    completion_tokens=usage_tracker.get("completion_tokens", 0),
                    total_tokens=usage_tracker.get("total_tokens", 0),
                    model_name=usage_tracker.get("model", settings.llm_model),
                )
                session_db.add(assistant_msg)
                session_db.commit()
                session_db.refresh(assistant_msg)

                if collected_pcm_chunks:
                    merged_pcm = b"".join(collected_pcm_chunks)
                    ast_url, ast_dur = save_pcm_as_wav(
                        client_id=client_id,
                        conv_id=current_conversation_id,
                        msg_id=assistant_msg.id,
                        role="assistant",
                        pcm_bytes=merged_pcm,
                        sample_rate=24000,
                    )
                    assistant_msg.audio_url = ast_url
                    assistant_msg.audio_duration = ast_dur
                    assistant_msg.audio_mime = "audio/wav"
                    session_db.commit()
                    assistant_audio_url = ast_url

                # Batch fallback if streaming TTS did not produce audio
                elif not audio_synthesized and settings.elevenlabs_api_key:
                    try:
                        audio_bytes, mime = synthesize_voice(final_response_text, voice_id)
                        ast_url, ast_dur = save_audio_file(
                            client_id=client_id,
                            conv_id=current_conversation_id,
                            msg_id=assistant_msg.id,
                            role="assistant",
                            audio_bytes=audio_bytes,
                            extension="mp3",
                        )
                        assistant_msg.audio_url = ast_url
                        assistant_msg.audio_duration = ast_dur
                        assistant_msg.audio_mime = mime
                        session_db.commit()
                        assistant_audio_url = ast_url

                        await websocket.send_json({
                            "type": "audio_chunk",
                            "audio_base64": base64.b64encode(audio_bytes).decode(),
                            "mime_type": mime,
                            "conversation_id": current_conversation_id,
                        })
                    except Exception as synth_err:
                        clean_err = str(synth_err).encode("ascii", "replace").decode("ascii")
                        print(f"Fallback synthesis error: {clean_err}")

            # Update conversation metadata (title, summary, duration)
            update_conversation_metadata(
                conv_id=current_conversation_id,
                db=session_db,
                user_query=user_query,
                channel="voice_realtime",
            )

            perf_tracker["total_turn_ms"] = round((time.perf_counter() - t_turn_start) * 1000, 1)
            if perf_tracker.get("first_result_ms", 0) == 0:
                perf_tracker["first_result_ms"] = perf_tracker["total_turn_ms"]
            latency_report = analyze_latency_reasons(
                perf_tracker,
                prompt_tokens=usage_tracker.get("prompt_tokens", 0),
            )
            print(
                f"[Perf] Client={client_id} Conv={current_conversation_id} | "
                f"Fetch={latency_report['total_fetch_ms']}ms (STT={latency_report['stt_ms']}ms "
                f"Retrieval={latency_report['retrieval_total_ms']}ms [Embed={latency_report['embedding_ms']}ms "
                f"VecDB={latency_report['vector_db_ms']}ms Graph={latency_report['graph_ms']}ms SQL={latency_report['sql_ms']}ms] "
                f"LLM_TTFT={latency_report['llm_ttft_ms']}ms TTS_First={latency_report['tts_first_audio_ms']}ms) | "
                f"Slow={latency_report['is_slow']} Bottleneck={latency_report['bottleneck_stage']}"
            )

            await websocket.send_json({
                "type": "agent_turn_finished",
                "full_response": final_response_text,
                "conversation_id": current_conversation_id,
                "assistant_audio_url": assistant_audio_url,
                "user_audio_url": user_msg.audio_url if "user_msg" in locals() else None,
                "latency_metrics": latency_report,
                "token_usage": {
                    "prompt_tokens": usage_tracker.get("prompt_tokens", 0),
                    "completion_tokens": usage_tracker.get("completion_tokens", 0),
                    "total_tokens": usage_tracker.get("total_tokens", 0),
                    "model": usage_tracker.get("model", settings.llm_model),
                    "cost_usd": turn_cost,
                    "estimated": usage_tracker.get("estimated", False),
                },
            })
        except Exception as turn_err:
            clean_err = str(turn_err).encode("ascii", "replace").decode("ascii")
            print(f"Turn execution error: {clean_err}")
            await websocket.send_json({
                "type": "error",
                "message": f"Voice turn error: {clean_err}",
            })
        finally:
            session_db.close()

    try:
        while True:
            raw_msg = await websocket.receive_text()
            try:
                data = json.loads(raw_msg)
            except Exception:
                continue

            msg_type = data.get("type")

            # Case 0: Heartbeat Ping/Pong
            if msg_type == "ping":
                await websocket.send_json({"type": "pong", "timestamp": data.get("timestamp")})
                continue

            # Case 1: User Barge-In / Interruption
            if msg_type == "interrupt":
                if active_turn_task and not active_turn_task.done():
                    active_turn_task.cancel()
                    active_turn_task = None
                await websocket.send_json({
                    "type": "interrupted",
                    "conversation_id": current_conversation_id,
                })

            # Case 2: Real-time user transcription (from browser STT or fast client)
            elif msg_type == "user_transcription":
                user_text = data.get("text", "").strip()
                if not user_text:
                    continue
                if len(user_text) > settings.max_query_chars:
                    await websocket.send_json({
                        "type": "error",
                        "message": f"Query exceeds maximum length ({settings.max_query_chars} characters).",
                    })
                    continue
                if not check_rate_limit(f"ws_turn:{client_ip}", settings.max_turns_per_minute, 60):
                    await websocket.send_json({
                        "type": "error",
                        "message": "Rate limit exceeded. Please wait before sending more requests.",
                    })
                    continue
                conv_id = data.get("conversation_id", current_conversation_id)
                audio_b64 = data.get("audio_base64")
                user_audio_bytes = None
                user_audio_ext = "webm"
                if audio_b64:
                    try:
                        if len(audio_b64) <= (settings.max_audio_upload_bytes * 4 // 3 + 1024):
                            user_audio_bytes = base64.b64decode(audio_b64)
                            filename = data.get("filename", "voice.webm")
                            if "wav" in filename:
                                user_audio_ext = "wav"
                    except Exception:
                        pass
                if user_text:
                    if active_turn_task and not active_turn_task.done():
                        active_turn_task.cancel()
                    active_turn_task = asyncio.create_task(
                        run_turn(
                            user_query=user_text,
                            conv_id=conv_id,
                            user_audio_bytes=user_audio_bytes,
                            user_audio_ext=user_audio_ext,
                        )
                    )

            # Case 3: Binary audio turn (transcribed via Whisper on backend)
            elif msg_type == "audio_turn":
                audio_b64 = data.get("audio_base64", "")
                filename = data.get("filename", "voice.webm")
                conv_id = data.get("conversation_id", current_conversation_id)

                if not audio_b64:
                    await websocket.send_json({
                        "type": "error",
                        "message": "No audio data received. Please try speaking again.",
                    })
                    continue

                if len(audio_b64) > (settings.max_audio_upload_bytes * 4 // 3 + 1024):
                    await websocket.send_json({
                        "type": "error",
                        "message": "Audio recording exceeds maximum allowed size (10 MB).",
                    })
                    continue

                if not check_rate_limit(f"ws_turn:{client_ip}", settings.max_turns_per_minute, 60):
                    await websocket.send_json({
                        "type": "error",
                        "message": "Rate limit exceeded. Please wait before sending more requests.",
                    })
                    continue

                budget_db = SessionLocal()
                try:
                    budget_ok, today_spend = check_daily_spend_budget(budget_db)
                finally:
                    budget_db.close()
                if not budget_ok:
                    await websocket.send_json({
                        "type": "error",
                        "message": (
                            f"Daily AI spend safeguard reached (${today_spend:.2f} / "
                            f"${settings.max_daily_ai_spend_usd:.2f}). Adjust MAX_DAILY_AI_SPEND_USD to resume."
                        ),
                    })
                    continue

                raw_audio = base64.b64decode(audio_b64)
                if len(raw_audio) < 1000:
                    await websocket.send_json({
                        "type": "error",
                        "message": "Audio recording was too short or silent. Please speak clearly for at least 1-2 seconds.",
                    })
                    continue
                if len(raw_audio) > settings.max_audio_upload_bytes:
                    await websocket.send_json({
                        "type": "error",
                        "message": "Audio recording exceeds maximum allowed size (10 MB).",
                    })
                    continue

                try:
                    await websocket.send_json({
                        "type": "agent_thinking",
                        "conversation_id": conv_id,
                        "stage": "Transcribing your speech with Whisper…",
                    })
                    t_stt_start = time.perf_counter()
                    transcript = await asyncio.to_thread(transcribe_audio, raw_audio, filename, executive_name)
                    stt_ms = round((time.perf_counter() - t_stt_start) * 1000, 1)
                    if not transcript or not transcript.strip():
                        await websocket.send_json({
                            "type": "error",
                            "message": "No clear speech detected in recording. Please check your microphone and speak clearly.",
                        })
                        continue

                    await websocket.send_json({
                        "type": "user_transcript",
                        "text": transcript,
                        "conversation_id": conv_id,
                    })
                    if active_turn_task and not active_turn_task.done():
                        active_turn_task.cancel()
                    active_turn_task = asyncio.create_task(
                        run_turn(
                            user_query=transcript,
                            conv_id=conv_id,
                            user_audio_bytes=raw_audio,
                            user_audio_ext="webm" if "webm" in filename else "wav",
                            stt_ms=stt_ms,
                        )
                    )
                except Exception as stt_err:
                    clean_err = str(stt_err).encode("ascii", "replace").decode("ascii")
                    await websocket.send_json({
                        "type": "error",
                        "message": f"Transcription error: {clean_err}",
                    })

            # Case 4: Heartbeat ping
            elif msg_type == "ping":
                await websocket.send_json({"type": "pong", "timestamp": data.get("timestamp")})

    except WebSocketDisconnect:
        print(f"[WebSocket] Client {client_id} disconnected normally.")
        if active_turn_task and not active_turn_task.done():
            active_turn_task.cancel()
    except Exception as loop_err:
        import traceback
        traceback.print_exc()
        clean_err = str(loop_err).encode("ascii", "replace").decode("ascii")
        print(f"[WebSocket] Session exception for client {client_id}: {clean_err}")
        if active_turn_task and not active_turn_task.done():
            active_turn_task.cancel()

