'use client';

import { useEffect, useState } from 'react';
import { getApiUrl, getAdminKey } from '../utils/api';

export function TokenUsageDashboard({
  clientId,
  executiveName,
}: {
  clientId: number;
  executiveName: string;
}) {
  const [clientUsage, setClientUsage] = useState<any>(null);
  const [globalUsage, setGlobalUsage] = useState<any>(null);
  const [keyStatus, setKeyStatus] = useState<any>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [testingKey, setTestingKey] = useState<boolean>(false);
  const [viewMode, setViewMode] = useState<'client' | 'global'>('client');
  const [error, setError] = useState<string | null>(null);

  const API = getApiUrl();
  const KEY = getAdminKey();

  async function loadData() {
    setLoading(true);
    setError(null);
    try {
      // 1. Fetch Client Usage
      const [cRes, gRes] = await Promise.all([
        fetch(`${API}/api/clients/${clientId}/tokens/usage`, {
          headers: { 'X-Admin-Key': KEY },
        }),
        fetch(`${API}/api/tokens/usage`, {
          headers: { 'X-Admin-Key': KEY },
        }),
      ]);

      if (cRes.ok) setClientUsage(await cRes.json());
      if (gRes.ok) setGlobalUsage(await gRes.json());
    } catch (err: any) {
      setError(err.message || 'Failed to connect to backend.');
    } finally {
      setLoading(false);
    }
  }

  async function checkKeyStatus() {
    setTestingKey(true);
    try {
      const res = await fetch(`${API}/api/tokens/test-key`, {
        headers: { 'X-Admin-Key': KEY },
      });
      if (res.ok) {
        setKeyStatus(await res.json());
      } else {
        setKeyStatus({ ok: false, message: 'Server returned error testing key.' });
      }
    } catch (err: any) {
      setKeyStatus({ ok: false, message: err.message || 'Network error testing API key.' });
    } finally {
      setTestingKey(false);
    }
  }

  useEffect(() => {
    loadData();
    checkKeyStatus();
  }, [clientId]);

  const activeStats = viewMode === 'client' ? clientUsage : globalUsage;

  return (
    <div className="space-y-6 animate-fade-in text-slate-200">
      {/* Header & Controls */}
      <div className="card p-5 bg-[#0e1424] border border-[#232d42] flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2.5">
            <span className="text-xl">🪙</span>
            <h3 className="text-lg font-bold text-white tracking-wide">
              AI Token &amp; Spend Tracker
            </h3>
          </div>
          <p className="text-xs text-slate-400 mt-1">
            Real-time OpenAI API key validation, token volume consumption, and USD cost telemetry.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <div className="flex rounded-lg bg-[#141b2e] p-1 border border-slate-800 text-xs font-medium">
            <button
              type="button"
              onClick={() => setViewMode('client')}
              className={`px-3 py-1.5 rounded-md transition ${
                viewMode === 'client'
                  ? 'bg-violet-600 text-white font-bold shadow'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              👤 {executiveName}
            </button>
            <button
              type="button"
              onClick={() => setViewMode('global')}
              className={`px-3 py-1.5 rounded-md transition ${
                viewMode === 'global'
                  ? 'bg-violet-600 text-white font-bold shadow'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              🌐 All Clients
            </button>
          </div>

          <button
            type="button"
            onClick={loadData}
            disabled={loading}
            className="text-xs px-3 py-2 rounded-lg bg-[#161f36] hover:bg-[#1e2a4a] border border-[#2b3754] text-slate-300 hover:text-white transition flex items-center gap-1.5 cursor-pointer"
            title="Refresh metrics from PostgreSQL"
          >
            <span>↻</span>
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {/* API Key Health & Connectivity Card */}
      <div className="card p-5 bg-[#0c1220] border border-[#232d42] space-y-3">
        <div className="flex items-center justify-between flex-wrap gap-2">
          <div className="flex items-center gap-2">
            <span className="text-sm">🔑</span>
            <h4 className="text-sm font-bold text-slate-200">
              OpenAI API Key Connection Status
            </h4>
          </div>

          <button
            type="button"
            onClick={checkKeyStatus}
            disabled={testingKey}
            className="text-xs px-3 py-1.5 rounded-lg bg-violet-950/60 hover:bg-violet-900/60 border border-violet-700/50 text-violet-300 hover:text-white transition flex items-center gap-1.5 cursor-pointer"
          >
            {testingKey ? <span>⏳ Testing…</span> : <span>🔍 Test Connection</span>}
          </button>
        </div>

        {keyStatus ? (
          <div
            className={`p-3.5 rounded-xl border flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-xs ${
              keyStatus.ok
                ? 'bg-emerald-950/30 border-emerald-500/40 text-emerald-200'
                : 'bg-red-950/30 border-red-500/40 text-red-200'
            }`}
          >
            <div className="flex items-center gap-2.5">
              <span className="text-base">{keyStatus.ok ? '✅' : '❌'}</span>
              <div>
                <strong className="block font-semibold">
                  {keyStatus.ok ? 'API Key Active & Authenticated' : 'API Key Connection Error'}
                </strong>
                <span className="text-[11px] opacity-90">{keyStatus.message}</span>
              </div>
            </div>

            <div className="flex items-center gap-2 font-mono text-[11px] opacity-90 self-start sm:self-auto">
              {keyStatus.key_preview && (
                <span className="px-2 py-0.5 rounded bg-black/40 border border-white/10">
                  Key: {keyStatus.key_preview}
                </span>
              )}
              {keyStatus.configured_model && (
                <span className="px-2 py-0.5 rounded bg-black/40 border border-white/10">
                  Model: {keyStatus.configured_model}
                </span>
              )}
            </div>
          </div>
        ) : (
          <div className="text-xs text-slate-500 italic">Verifying API key connectivity…</div>
        )}
      </div>

      {error && (
        <div className="p-4 rounded-xl bg-red-950/50 border border-red-500/40 text-red-200 text-xs">
          ⚠️ {error}
        </div>
      )}

      {/* KPI Stats Grid */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        {/* Total Tokens */}
        <div className="card p-4 bg-[#0e1424] border border-[#232d42]">
          <div className="text-[11px] font-bold text-slate-400 uppercase tracking-wider flex items-center gap-1.5">
            <span>🪙</span> Total Tokens
          </div>
          <div className="text-2xl font-black text-white mt-1.5">
            {activeStats ? (activeStats.total_tokens || 0).toLocaleString() : '0'}
          </div>
          <div className="text-[11px] text-slate-500 mt-1">
            {viewMode === 'client' ? `For ${executiveName}` : 'All system clients'}
          </div>
        </div>

        {/* Estimated USD Cost */}
        <div className="card p-4 bg-[#0e1424] border border-[#232d42]">
          <div className="text-[11px] font-bold text-slate-400 uppercase tracking-wider flex items-center gap-1.5">
            <span>💵</span> Estimated Cost
          </div>
          <div className="text-2xl font-black text-emerald-400 mt-1.5">
            ${activeStats ? (activeStats.estimated_cost_usd ?? activeStats.estimated_total_cost_usd ?? 0).toFixed(4) : '0.0000'}
          </div>
          <div className="text-[11px] text-slate-500 mt-1">
            Based on active model pricing
          </div>
        </div>

        {/* Prompt vs Completion */}
        <div className="card p-4 bg-[#0e1424] border border-[#232d42]">
          <div className="text-[11px] font-bold text-slate-400 uppercase tracking-wider flex items-center gap-1.5">
            <span>📥</span> Input vs Output
          </div>
          <div className="text-sm font-mono font-bold text-slate-200 mt-2 space-y-0.5">
            <div>In: {activeStats ? (activeStats.prompt_tokens ?? activeStats.total_prompt_tokens ?? 0).toLocaleString() : 0} tok</div>
            <div className="text-violet-400">Out: {activeStats ? (activeStats.completion_tokens ?? activeStats.total_completion_tokens ?? 0).toLocaleString() : 0} tok</div>
          </div>
        </div>

        {/* Turns Tracked */}
        <div className="card p-4 bg-[#0e1424] border border-[#232d42]">
          <div className="text-[11px] font-bold text-slate-400 uppercase tracking-wider flex items-center gap-1.5">
            <span>🎙️</span> Tracked Turns
          </div>
          <div className="text-2xl font-black text-slate-200 mt-1.5">
            {activeStats ? (activeStats.turns_tracked ?? activeStats.total_turns_tracked ?? 0) : '0'}
          </div>
          <div className="text-[11px] text-slate-500 mt-1">
            Recorded voice turns in DB
          </div>
        </div>
      </div>

      {/* Global Client Breakdown (If in Global View) */}
      {viewMode === 'global' && globalUsage?.clients && (
        <div className="card p-5 bg-[#0e1424] border border-[#232d42] space-y-3">
          <h4 className="text-sm font-bold text-slate-200 uppercase tracking-wider">
            Token Consumption by Client
          </h4>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs font-mono">
              <thead>
                <tr className="border-b border-slate-800 text-slate-400 uppercase text-[10px]">
                  <th className="py-2.5 px-3">Client</th>
                  <th className="py-2.5 px-3">Executive</th>
                  <th className="py-2.5 px-3">Turns</th>
                  <th className="py-2.5 px-3">Prompt</th>
                  <th className="py-2.5 px-3">Completion</th>
                  <th className="py-2.5 px-3">Total Tokens</th>
                  <th className="py-2.5 px-3 text-right">Est. Cost</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {globalUsage.clients.map((c: any) => (
                  <tr key={c.client_id} className="hover:bg-slate-900/40">
                    <td className="py-2.5 px-3 font-sans font-semibold text-white">{c.client_name}</td>
                    <td className="py-2.5 px-3 font-sans text-slate-300">{c.executive_name}</td>
                    <td className="py-2.5 px-3 text-slate-400">{c.turns_count}</td>
                    <td className="py-2.5 px-3 text-slate-400">{c.prompt_tokens.toLocaleString()}</td>
                    <td className="py-2.5 px-3 text-slate-400">{c.completion_tokens.toLocaleString()}</td>
                    <td className="py-2.5 px-3 font-bold text-violet-300">{c.total_tokens.toLocaleString()}</td>
                    <td className="py-2.5 px-3 text-right font-bold text-emerald-400">
                      ${c.estimated_cost_usd.toFixed(4)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Recent Turn Activity Feed */}
      <div className="card p-5 bg-[#0e1424] border border-[#232d42] space-y-3">
        <div className="flex items-center justify-between">
          <h4 className="text-sm font-bold text-slate-200 uppercase tracking-wider">
            Recent Voice Turns &amp; Token Breakdown
          </h4>
          <span className="text-[11px] font-mono text-slate-500">
            {activeStats?.recent_turns?.length || 0} turns shown
          </span>
        </div>

        {activeStats?.recent_turns && activeStats.recent_turns.length > 0 ? (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs font-mono">
              <thead>
                <tr className="border-b border-slate-800 text-slate-400 uppercase text-[10px]">
                  <th className="py-2.5 px-3">Time</th>
                  <th className="py-2.5 px-3">Role</th>
                  <th className="py-2.5 px-3">Preview</th>
                  <th className="py-2.5 px-3">Model</th>
                  <th className="py-2.5 px-3">In</th>
                  <th className="py-2.5 px-3">Out</th>
                  <th className="py-2.5 px-3">Total</th>
                  <th className="py-2.5 px-3 text-right">Est. Cost</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {activeStats.recent_turns.map((turn: any) => (
                  <tr key={turn.message_id} className="hover:bg-slate-900/40">
                    <td className="py-2.5 px-3 text-slate-400 whitespace-nowrap">
                      {turn.created_at ? new Date(turn.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '—'}
                    </td>
                    <td className="py-2.5 px-3">
                      <span className="px-1.5 py-0.5 rounded text-[10px] bg-violet-950/60 text-violet-300 border border-violet-800/40">
                        {turn.role}
                      </span>
                    </td>
                    <td className="py-2.5 px-3 font-sans text-slate-300 max-w-xs truncate" title={turn.snippet}>
                      {turn.snippet}
                    </td>
                    <td className="py-2.5 px-3 text-slate-400 text-[11px]">
                      {turn.model_name || 'gpt-4o-mini'}
                    </td>
                    <td className="py-2.5 px-3 text-slate-400">{turn.prompt_tokens}</td>
                    <td className="py-2.5 px-3 text-slate-400">{turn.completion_tokens}</td>
                    <td className="py-2.5 px-3 font-bold text-violet-300">{turn.total_tokens}</td>
                    <td className="py-2.5 px-3 text-right font-bold text-emerald-400">
                      ${turn.estimated_cost_usd.toFixed(5)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="p-8 text-center text-slate-500 text-xs">
            No token activity recorded yet. Speak to the agent to generate your first live turn metrics!
          </div>
        )}
      </div>
    </div>
  );
}
