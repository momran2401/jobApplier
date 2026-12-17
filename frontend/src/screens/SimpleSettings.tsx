import {useEffect, useState} from 'react';
import {api, PanelProps} from '../api';
import {PageHead, Panel} from '../ui';

/** Switches between the new and the classic view. Same data in both, so nothing is lost either way. */
export function ViewSwitch({view, run, busy}: {view: 'new' | 'classic', run: PanelProps['run'], busy: string}) {
  const pick = (v: string) => v !== view && run('view', async () => {await api('/settings', 'PUT', {ui_view: v}); location.reload();});
  return <Panel title="View" sub="Both views use the same jobs, profile and documents. Switch whenever you like.">
    <div className="mode-pick">{[['new', 'New view', 'Paste links, get a match score, then tailor a resume and cover letter.'],
      ['classic', 'Classic view', 'Everything from before: auto-fill, tracker, companies, networking and all settings.']].map(([v, t, d]) =>
      <label key={v} className={'mode-opt' + (view === v ? ' on' : '')}><input type="radio" name="view" disabled={!!busy} checked={view === v} onChange={() => pick(v)}/><strong>{t}</strong><small>{d}</small></label>)}</div>
  </Panel>;
}

/** The hosted AIs, in the order offered. */
export const AIS: [string, string][] = [['codex', 'ChatGPT · Plus login'], ['claude', 'Claude · plan login'], ['gemini', 'Gemini · Google login'], ['anthropic', 'Claude · API key (paid per use)']];
export const defaultModel = (provider: string, local: string) => ({codex: 'default', claude: 'claude-opus-5-5', gemini: 'gemini-4-hydrogen', anthropic: 'claude-opus-5-5'} as Record<string, string>)[provider] || local;

/** Asks the app whether an AI is signed in, and says what to run when it isn't. */
export function AiStatus({provider, name}: {provider: string, name?: string}) {
  const [r, setR] = useState<{ready: boolean, message: string} | null>(null), [n, setN] = useState(0);
  useEffect(() => {
    let live = true;
    setR(null);
    api('/ai/status?provider=' + provider).then(x => live && setR(x)).catch(e => live && setR({ready: false, message: e.message}));
    return () => {live = false;};
  }, [provider, n]);
  const [text, cmd] = (r?.message || '').split(/(?<=run): /);
  return <p className={'small ' + (!r ? 'muted' : r.ready ? 'ok-text' : 'warn-text')} aria-live="polite">{name && <b>{name}: </b>}{!r ? 'Checking sign-in' : r.ready ? 'Signed in.' : <>{text}{cmd && <> <code>{cmd}</code></>} <button type="button" className="text-link" onClick={() => setN(n + 1)}>Check again</button></>}</p>;
}

export function SimpleSettings({state, run, busy}: PanelProps) {
  const s = state.settings;
  const save = (changes: Record<string, unknown>) => run('settings', () => api('/settings', 'PUT', changes), 'Saved.');
  const isClaude = s.provider === 'claude' || s.provider === 'anthropic';
  const scorers: string[] = s.score_with || [], SCORERS = AIS.filter(([v]) => v !== 'anthropic');
  const backup = s.backup_ai && s.backup_ai !== s.provider ? s.backup_ai : '';
  return <div className="page narrow">
    <PageHead title="Settings"/>
    <ViewSwitch view="new" run={run} busy={busy}/>
    <Panel title="AI connection" sub="Used to read postings, score them and write your resume and letters.">
      <div className="form-grid">
        <label className="field">AI<select disabled={!!busy} value={s.provider} onChange={e => save({provider: e.target.value, model: defaultModel(e.target.value, s.fallback_model), ...(e.target.value === s.backup_ai ? {backup_ai: ''} : {})})}>
          {AIS.map(([v, t]) => <option key={v} value={v}>{t}</option>)}<option value="ollama">Ollama · on this Mac</option></select></label>
        {isClaude && <label className="field">Model<select disabled={!!busy} value={s.model} onChange={e => save({model: e.target.value})}>
          <option value="claude-opus-5-5">Opus 5.5 · stronger</option><option value="claude-sonnet-5-5">Sonnet 5.5 · lighter</option>
          {!['claude-opus-5-5', 'claude-sonnet-5-5'].includes(s.model) && <option value={s.model}>{s.model}</option>}</select></label>}
        {s.provider !== 'ollama' && <label className="field">Effort<select disabled={!!busy} value={s.effort} onChange={e => save({effort: e.target.value})}>
          <option value="low">Low · fastest</option><option value="medium">Medium</option><option value="high">High · most careful</option></select></label>}
        {s.provider !== 'ollama' && <label className="field">If it hits its limit, continue with<select disabled={!!busy} value={backup} onChange={e => save({backup_ai: e.target.value})}>
          <option value="">No other AI</option>{AIS.filter(([v]) => v !== s.provider).map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select></label>}
      </div>
      {s.provider === 'codex' && <label className="check" style={{marginTop: 14}}><input type="checkbox" disabled={!!busy} checked={!!s.fast_mode} onChange={e => save({fast_mode: e.target.checked})}/>Fast mode. Same model, quicker answers, but it uses up your ChatGPT limit sooner.</label>}
      <div style={{marginTop: 14}}><AiStatus provider={s.provider} name={backup ? 'Main' : undefined}/>
        {backup && <AiStatus provider={backup} name="Backup"/>}</div>
    </Panel>
    <Panel title="Match score" sub="Each AI you tick scores the job on its own, and you see the average. One that’s out of credits is left out.">
      {SCORERS.map(([v, t]) => <div className="scorer" key={v}><label className="check"><input type="checkbox" disabled={!!busy} checked={scorers.includes(v)}
        onChange={e => save({score_with: SCORERS.map(([x]) => x).filter(x => x === v ? e.target.checked : scorers.includes(x))})}/>{t.split(' · ')[0]}</label>{scorers.includes(v) && <AiStatus provider={v}/>}</div>)}
      {scorers.length === 0 && <p className="small muted">With none ticked, your main AI scores alone.</p>}
    </Panel>
    <p className="small muted">The tracker sheet, email monitor and Mac sync keep running as you set them up. Change them in the classic view’s Settings.</p>
  </div>;
}
