'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { getApiUrl, getAdminKey } from '../../utils/api';

export default function GlobalTokensPage() {
  const [usageData, setUsageData] = useState<any>(null);
  const [keyStatus, setKeyStatus] = useState<any>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [testingKey, setTestingKey] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const API = getApiUrl();
  const KEY = getAdminKey();

  async function loadMetrics() {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${API}/api/tokens/usage`, {
        headers: { 'X-Admin-Key': KEY },
      });
      if (!res.ok) throw new Error('Failed to fetch token usage data.');
      const data = await res.json();
      setUsageData(data);
    } catch (err: any) {
      setError(err.message || 'Error communicating with backend.');
    } finally {
      setLoading(false);
    }
  }

  async function verifyKey() {
    setTestingKey(true);
    try {
      const res = await fetch(`${API}/api/tokens/test-key`, {
        headers: { 'X-Admin-Key': KEY },
      });
      if (res.ok) {
        setKeyStatus(await res.json());
      } else {
        setKeyStatus({ ok: false, message: 'Server error validating API key.' });
      }
    } catch (err: any) {
      setKeyStatus({ ok: false, message: err.message || 'Network error verifying key.' });
    } finally {
      setTestingKey(false);
    }
  }

  useEffect(() => {
    loadMetrics();
    verifyKey();
  }, []);

  return (
    <main className="min-h-screen p-6 md:p-10 text-slate-200">
      {/* Top Header */}
      <header className="max-w-7xl mx-auto mb-8 flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <div className="text-sm text-violet-400 font-bold tracking-widest uppercase">
            EXECUTIVEMIND AI
          </div>
          <h1 className="text-3xl md:text-4xl font-black mt-1 text-white">
            Global Token &amp; API Key Tracker
          </h1>
          <p className="text-slate-400 mt-2">
            Centralized telemetry for OpenAI API key status, token volume consumption, and cost tracking.
          </p>
        </div>

        {/* Global Navigation Switcher */}
        <nav className="flex items-center gap-2 p-1.5 bg-[#0f1424] rounded-2xl border border-slate-800 shadow-xl self-start md:self-center">
          <Link
            id="nav-tab-clients"
            href="/"
            className="flex items-center gap-2 px-4 py-2 rounded-xl text-xs font-bold text-slate-400 hover:text-white hover:bg-slate-800/50 transition-all"
          >
            <span>🏢</span>
            <span>Executive Clients</span>
          </Link>

          <Link
            id="nav-tab-voices"
            href="/voices"
            className="flex items-center gap-2 px-4 py-2 rounded-xl text-xs font-bold text-slate-400 hover:text-white hover:bg-slate-800/50 transition-all"
          >
            <span>🎙</span>
            <span>Voice Clones</span>
          </Link>

          <Link
            id="nav-tab-tokens"
            href="/tokens"
            className="flex items-center gap-2 px-4 py-2 rounded-xl text-xs font-bold bg-violet-600 text-white shadow-md shadow-violet-950/50 transition-all"
          >
            <span>🪙</span>
            <span>Token &amp; Spend</span>
          </Link>
        </nav>
      </header>

      <div className="max-w-7xl mx-auto space-y-6">
        {/* API Key Health & Connectivity Card */}
        <div className="card p-5 bg-[#0c1220] border border-[#232d42] space-y-3.5 shadow-lg">
          <div className="flex items-center justify-between flex-wrap gap-2">
            <div className="flex items-center gap-2.5">
              <span className="text-lg">🔑</span>
              <div>
                <h3 className="text-sm font-bold text-white uppercase tracking-wider">
                  Configured AI Provider &amp; API Key Status
                </h3>
                <span className="text-xs text-slate-400">
                  Target Endpoint: {keyStatus?.base_url || 'https://api.openai.com/v1'}
                </span>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={verifyKey}
                disabled={testingKey}
                className="text-xs px-3.5 py-1.5 rounded-lg bg-violet-950/70 hover:bg-violet-900/70 border border-violet-700/50 text-violet-300 hover:text-white transition flex items-center gap-1.5 cursor-pointer font-medium"
              >
                {testingKey ? <span>⏳ Testing…</span> : <span>🔍 Test Connection</span>}
              </button>

              <button
                type="button"
                onClick={loadMetrics}
                disabled={loading}
                className="text-xs px-3 py-1.5 rounded-lg bg-[#161f36] hover:bg-[#1e2a4a] border border-[#2b3754] text-slate-300 hover:text-white transition flex items-center gap-1.5 cursor-pointer"
              >
                <span>↻</span>
                <span>Refresh Data</span>
              </button>
            </div>
          </div>

          {keyStatus ? (
            <div
              className={`p-4 rounded-xl border flex flex-col md:flex-row md:items-center justify-between gap-3 text-xs ${
                keyStatus.ok
                  ? 'bg-emerald-950/40 border-emerald-500/50 text-emerald-200'
                  : 'bg-red-950/40 border-red-500/50 text-red-200'
              }`}
            >
              <div className="flex items-center gap-3">
                <span className="text-xl">{keyStatus.ok ? '✅' : '❌'}</span>
                <div>
                  <strong className="block font-bold text-sm">
                    {keyStatus.ok
                      ? `${keyStatus.provider} API Key Active & Valid`
                      : 'AI API Key Authentication Failed'}
                  </strong>
                  <span className="text-xs opacity-90">{keyStatus.message}</span>
                </div>
              </div>

              <div className="flex items-center gap-2 font-mono text-xs opacity-95 flex-wrap">
                {keyStatus.key_preview && (
                  <span className="px-2.5 py-1 rounded bg-black/50 border border-white/10 font-bold">
                    Key: {keyStatus.key_preview}
                  </span>
                )}
                {keyStatus.configured_model && (
                  <span className="px-2.5 py-1 rounded bg-black/50 border border-white/10">
                    Model: {keyStatus.configured_model}
                  </span>
                )}
                {keyStatus.models_available > 0 && (
                  <span className="px-2.5 py-1 rounded bg-emerald-900/60 border border-emerald-500/40 text-emerald-300">
                    {keyStatus.models_available} Models Online
                  </span>
                )}
              </div>
            </div>
          ) : (
            <div className="text-xs text-slate-500 italic p-3">Verifying API key connection…</div>
          )}
        </div>

        {error && (
          <div className="p-4 rounded-xl bg-red-950/60 border border-red-500/40 text-red-200 text-xs">
            ⚠️ {error}
          </div>
        )}

        {/* Global KPI Summary Cards */}
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
          <div className="card p-5 bg-[#0e1424] border border-[#232d42]">
            <div className="text-[11px] font-bold text-slate-400 uppercase tracking-wider flex items-center gap-1.5">
              <span>🪙</span> Total System Tokens
            </div>
            <div className="text-3xl font-black text-white mt-2">
              {usageData ? (usageData.total_tokens || 0).toLocaleString() : '0'}
            </div>
            <div className="text-[11px] text-slate-500 mt-1">
              All executive clients combined
            </div>
          </div>

          <div className="card p-5 bg-[#0e1424] border border-[#232d42]">
            <div className="text-[11px] font-bold text-slate-400 uppercase tracking-wider flex items-center gap-1.5">
              <span>💵</span> Total Estimated Spend
            </div>
            <div className="text-3xl font-black text-emerald-400 mt-2">
              ${usageData ? (usageData.estimated_total_cost_usd || 0).toFixed(4) : '0.0000'}
            </div>
            <div className="text-[11px] text-slate-500 mt-1">
              Model: {usageData?.configured_model || 'gpt-4o-mini'}
            </div>
          </div>

          <div className="card p-5 bg-[#0e1424] border border-[#232d42]">
            <div className="text-[11px] font-bold text-slate-400 uppercase tracking-wider flex items-center gap-1.5">
              <span>📥</span> Input vs Output
            </div>
            <div className="text-sm font-mono font-bold text-slate-200 mt-2 space-y-1">
              <div>In: {usageData ? (usageData.total_prompt_tokens || 0).toLocaleString() : 0} tok</div>
              <div className="text-violet-400">Out: {usageData ? (usageData.total_completion_tokens || 0).toLocaleString() : 0} tok</div>
            </div>
          </div>

          <div className="card p-5 bg-[#0e1424] border border-[#232d42]">
            <div className="text-[11px] font-bold text-slate-400 uppercase tracking-wider flex items-center gap-1.5">
              <span>🎙️</span> Total Turns Tracked
            </div>
            <div className="text-3xl font-black text-slate-200 mt-2">
              {usageData ? (usageData.total_turns_tracked || 0) : '0'}
            </div>
            <div className="text-[11px] text-slate-500 mt-1">
              Stored in PostgreSQL `messages`
            </div>
          </div>
        </div>

        {/* Per-Client Breakdown Table */}
        <div className="card p-5 bg-[#0e1424] border border-[#232d42] space-y-3.5 shadow-md">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-white uppercase tracking-wider flex items-center gap-2">
              <span>🏢</span> Client-by-Client Token &amp; Cost Breakdown
            </h3>
            <span className="text-xs px-2 py-0.5 rounded-full bg-violet-500/20 text-violet-300 font-bold border border-violet-500/30">
              {usageData?.clients?.length || 0} Clients
            </span>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs font-mono">
              <thead>
                <tr className="border-b border-slate-800 text-slate-400 uppercase text-[10px]">
                  <th className="py-3 px-3">Client</th>
                  <th className="py-3 px-3">Executive Twin</th>
                  <th className="py-3 px-3">Company</th>
                  <th className="py-3 px-3">Turns</th>
                  <th className="py-3 px-3">Prompt</th>
                  <th className="py-3 px-3">Completion</th>
                  <th className="py-3 px-3">Total Tokens</th>
                  <th className="py-3 px-3 text-right">Est. Cost</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {usageData?.clients && usageData.clients.length > 0 ? (
                  usageData.clients.map((c: any) => (
                    <tr key={c.client_id} className="hover:bg-slate-900/50 transition">
                      <td className="py-3 px-3 font-sans font-bold text-white">{c.client_name}</td>
                      <td className="py-3 px-3 font-sans text-slate-300">{c.executive_name}</td>
                      <td className="py-3 px-3 font-sans text-slate-400">{c.company || '—'}</td>
                      <td className="py-3 px-3 text-slate-300">{c.turns_count}</td>
                      <td className="py-3 px-3 text-slate-400">{c.prompt_tokens.toLocaleString()}</td>
                      <td className="py-3 px-3 text-slate-400">{c.completion_tokens.toLocaleString()}</td>
                      <td className="py-3 px-3 font-bold text-violet-300">
                        {c.total_tokens.toLocaleString()}
                      </td>
                      <td className="py-3 px-3 text-right font-bold text-emerald-400">
                        ${c.estimated_cost_usd.toFixed(4)}
                      </td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan={8} className="py-6 text-center text-slate-500 italic">
                      No client usage recorded yet.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        {/* Global Activity Ledger */}
        <div className="card p-5 bg-[#0e1424] border border-[#232d42] space-y-3.5 shadow-md">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-white uppercase tracking-wider flex items-center gap-2">
              <span>📋</span> Recent Conversation Turns &amp; Spend Ledger
            </h3>
            <span className="text-[11px] font-mono text-slate-500">
              Last {usageData?.recent_turns?.length || 0} turns across all clients
            </span>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs font-mono">
              <thead>
                <tr className="border-b border-slate-800 text-slate-400 uppercase text-[10px]">
                  <th className="py-3 px-3">Time</th>
                  <th className="py-3 px-3">Client</th>
                  <th className="py-3 px-3">Preview</th>
                  <th className="py-3 px-3">Model</th>
                  <th className="py-3 px-3">In</th>
                  <th className="py-3 px-3">Out</th>
                  <th className="py-3 px-3">Total</th>
                  <th className="py-3 px-3 text-right">Est. Cost</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {usageData?.recent_turns && usageData.recent_turns.length > 0 ? (
                  usageData.recent_turns.map((turn: any) => (
                    <tr key={turn.message_id} className="hover:bg-slate-900/50 transition">
                      <td className="py-3 px-3 text-slate-400 whitespace-nowrap">
                        {turn.created_at
                          ? new Date(turn.created_at).toLocaleTimeString([], {
                              hour: '2-digit',
                              minute: '2-digit',
                            })
                          : '—'}
                      </td>
                      <td className="py-3 px-3 font-sans">
                        <span className="text-white font-semibold block">{turn.client_name || `Client #${turn.client_id}`}</span>
                        <span className="text-[10px] text-slate-400 block">{turn.executive_name || ''}</span>
                      </td>
                      <td className="py-3 px-3 font-sans text-slate-300 max-w-sm truncate" title={turn.snippet}>
                        {turn.snippet}
                      </td>
                      <td className="py-3 px-3 text-slate-400 text-[11px]">
                        {turn.model_name || 'gpt-4o-mini'}
                      </td>
                      <td className="py-3 px-3 text-slate-400">{turn.prompt_tokens}</td>
                      <td className="py-3 px-3 text-slate-400">{turn.completion_tokens}</td>
                      <td className="py-3 px-3 font-bold text-violet-300">{turn.total_tokens}</td>
                      <td className="py-3 px-3 text-right font-bold text-emerald-400">
                        ${turn.estimated_cost_usd.toFixed(5)}
                      </td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan={8} className="py-8 text-center text-slate-500 italic">
                      No turn metrics recorded yet. Start talking with an agent to see real-time rows populate!
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        {/* Server & Terminal Quick Reference */}
        <div className="card p-5 bg-[#0b101c] border border-slate-800 space-y-2.5 text-xs">
          <strong className="text-slate-200 block uppercase tracking-wider text-[11px]">
            ⚡ Direct Server &amp; SSH Terminal Verification Commands:
          </strong>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-2 font-mono text-[11px]">
            <div className="p-3 rounded-lg bg-[#111728] border border-slate-800">
              <span className="text-violet-400 block font-bold mb-1">Test Key Connection:</span>
              <code className="text-slate-300 select-all block bg-black/40 p-1.5 rounded text-[10px]">
                curl -s -H &quot;X-Admin-Key: &lt;YOUR_ADMIN_API_KEY&gt;&quot; http://localhost:3855/api/tokens/test-key | jq .
              </code>
            </div>

            <div className="p-3 rounded-lg bg-[#111728] border border-slate-800">
              <span className="text-violet-400 block font-bold mb-1">Global Usage Summary:</span>
              <code className="text-slate-300 select-all block bg-black/40 p-1.5 rounded text-[10px]">
                curl -s -H &quot;X-Admin-Key: &lt;YOUR_ADMIN_API_KEY&gt;&quot; http://localhost:3855/api/tokens/usage | jq .
              </code>
            </div>

            <div className="p-3 rounded-lg bg-[#111728] border border-slate-800">
              <span className="text-violet-400 block font-bold mb-1">Live Turn Streaming:</span>
              <code className="text-slate-300 select-all block bg-black/40 p-1.5 rounded text-[10px]">
                pm2 logs voiceclone | grep &quot;Token Usage&quot;
              </code>
            </div>
          </div>
        </div>
      </div>
    </main>
  );
}
