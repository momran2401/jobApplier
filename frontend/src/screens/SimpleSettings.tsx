import {useEffect, useState} from 'react';
import {ago, api, Obj, PanelProps} from '../api';
import {Button, PageHead, Panel} from '../ui';
import {ConnectionsPanel} from './Connections';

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

/** Opens Terminal on that AI's own sign-in, which finishes in your browser. Works for switching accounts too. */
export function Reconnect({provider, run, label = 'Reconnect', opened}: {provider: string, run?: PanelProps['run'], label?: string, opened?: () => void}) {
  const [note, setNote] = useState('');
  const go = async () => {
    const open = async () => {await api('/ai/reconnect', 'POST', {provider}); setNote('Finish signing in from the Terminal window.'); opened?.();};
    if (run) await run('reconnect', open); else await open().catch(e => setNote(e.message));
  };
  return <><button type="button" className="text-link" onClick={go}>{label}</button>{note && <span className="small muted"> {note}</span>}</>;
}

/** Asks the app whether an AI is signed in, and says what to run when it isn't. */
export function AiStatus({provider, name}: {provider: string, name?: string}) {
  const [r, setR] = useState<{ready: boolean, message: string} | null>(null), [n, setN] = useState(0);
  useEffect(() => {
    let live = true;
    setR(null);
    // the first look is free; checking again sends one tiny request, since a tool can be signed in and still refused
    api('/ai/status?provider=' + provider + (n ? '&test=true' : '')).then(x => live && setR(x)).catch(e => live && setR({ready: false, message: e.message}));
    return () => {live = false;};
  }, [provider, n]);
  const canReconnect = ['codex', 'claude', 'gemini'].includes(provider) && !/isn't installed/.test(r?.message || '');
  const [text, cmd] = canReconnect ? [(r?.message || '').replace(/ In Terminal, run: .*/, '')] : (r?.message || '').split(/(?<=run): /);
  return <p className={'ai-status small ' + (!r ? 'muted' : r.ready ? 'ok-text' : 'warn-text')} aria-live="polite">{name && <b>{name}: </b>}{!r ? 'Checking sign-in' : r.ready ? r.message || (n ? 'Connected and answering.' : 'Signed in.') : <>{text}{cmd && !canReconnect && <> <code>{cmd}</code></>}</>}
    {r && <span className="ai-actions">{canReconnect && <Reconnect provider={provider} label={r.ready ? 'Switch account' : 'Reconnect'}/>}<button type="button" className="text-link" onClick={() => setN(n + 1)}>{r.ready ? 'Test it' : 'Check again'}</button></span>}</p>;
}

/** The background scan (a macOS LaunchAgent), its email alerts and the daily AI limit. */
function DailyScan({state, run, busy}: PanelProps) {
  const [d, setD] = useState<Obj | null>(null), [script, setScript] = useState('');
  const copyScript = () => run('script', async () => {
    const r = await api('/tracker/script');
    try {await navigator.clipboard.writeText(r.script); setScript('');} catch {setScript(r.script); throw new Error('The browser blocked copying. Copy the script from the box below.');}
  }, 'Script copied.');
  const load = () => api('/daily-scan').then(setD).catch(() => setD(null));
  useEffect(() => {load();}, []);
  const hourName = (h: number) => `${h % 12 || 12} ${h < 12 ? 'AM' : 'PM'}`;
  const limit = state.settings.daily_scores ?? 5, choices = [...new Set([0, 3, 5, 10, 15, limit])].sort((a, b) => a - b);
  return <Panel title="Daily scan and alerts" sub="Looks for new postings once a day, even when JobApplier is closed. If your Mac was asleep or off, it catches up when it is back.">
    <div className="form-grid">
      <label className="check" style={{alignSelf: 'end'}}><input type="checkbox" disabled={!!busy || !d} checked={!!d?.on} onChange={e => run('daily', async () => setD(await api('/daily-scan', 'PUT', {on: e.target.checked})), e.target.checked ? 'Daily scan is on.' : 'Daily scan is off.')}/>Scan every day</label>
      <label className="field">Not before<select disabled={!!busy} value={state.settings.scan_hour ?? 8} onChange={e => run('settings', () => api('/settings', 'PUT', {scan_hour: +e.target.value}), 'Saved.')}>{Array.from({length: 24}, (_, h) => <option key={h} value={h}>{hourName(h)}</option>)}</select></label>
      <label className="check" style={{alignSelf: 'end'}}><input type="checkbox" disabled={!!busy || !d} checked={!!d?.alerts_here} onChange={e => run('daily', async () => setD(await api('/daily-scan', 'PUT', {alerts: e.target.checked})), e.target.checked ? 'Email alerts are on.' : 'Email alerts are off.')}/>Email me new roles worth applying to</label>
      <label className="field">New jobs the AI checks each day<select disabled={!!busy} value={limit} onChange={e => run('settings', () => api('/settings', 'PUT', {daily_scores: +e.target.value}), 'Saved.')}>{choices.map(n => <option key={n} value={n}>{n || 'None'}</option>)}</select></label>
    </div>
    {d?.alerts_here && <div className="row-actions"><Button disabled={!!busy} onClick={() => run('alert-test', () => api('/alerts/test', 'POST'), 'Test email sent. Check your inbox.')}>Send a test email</Button><Button disabled={!!busy} onClick={copyScript}>Copy the script</Button></div>}
    {d?.alerts_here && <p className="small muted">First time only: copy the script and paste it over the old one in your tracker sheet (Extensions → Apps Script), save, then Deploy → Manage deployments → Edit → New version.</p>}
    {script && <pre className="script">{script}</pre>}
    {d?.alerts_elsewhere && <p className="small muted">Another Mac sends the alerts now. Ticking the box moves them to this one.</p>}
    {d?.alert_error && <div className="hint warn">{d.alert_error}</div>}
    <p className="small muted" style={{marginTop: 14}}>{d?.last_ok ? `Last daily scan ${ago(d.last_ok)}${d.alerts_here && d.alert_note ? `, ${d.alert_note}` : ''}. ` : ''}A free screen ranks every posting by the skills it names. Your main AI then checks only the best new ones, up to the number above. {limit
      ? 'Emails cover jobs it scores 4 or higher' : 'With no AI checks, emails cover jobs with a high likely fit'}, posted in the last 48 hours, once each. They come from your own Gmail through your tracker sheet’s script. The first run sends nothing.</p>
  </Panel>;
}

export function SimpleSettings({state, run, busy, connectionsChanged}: PanelProps & {connectionsChanged?: () => void}) {
  const s = state.settings;
  const save = (changes: Record<string, unknown>) => run('settings', () => api('/settings', 'PUT', changes), 'Saved.');
  const isClaude = s.provider === 'claude' || s.provider === 'anthropic';
  const scorers: string[] = s.score_with || [], SCORERS = AIS.filter(([v]) => v !== 'anthropic');
  const backup = s.backup_ai && s.backup_ai !== s.provider ? s.backup_ai : '';
  return <div className="page narrow">
    <PageHead title="Settings"/>
    <ViewSwitch view="new" run={run} busy={busy}/>
    <DailyScan state={state} run={run} busy={busy}/>
    <ConnectionsPanel state={state} run={async (...a) => {const r = await run(...a); connectionsChanged?.(); return r;}} busy={busy}/>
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
    <Panel title="Match score" sub="Every AI checks you against the same list of requirements, and a fixed formula turns that into the score. You see the average. Scoring again gives the same number unless your profile or the posting changed, or another AI’s answer comes in.">
      {SCORERS.map(([v, t]) => <div className="scorer" key={v}><label className="check"><input type="checkbox" disabled={!!busy} checked={scorers.includes(v)}
        onChange={e => save({score_with: SCORERS.map(([x]) => x).filter(x => x === v ? e.target.checked : scorers.includes(x))})}/>{t.split(' · ')[0]}</label>{scorers.includes(v) && <AiStatus provider={v}/>}</div>)}
      {scorers.length === 0 && <p className="small muted">With none ticked, your main AI scores alone.</p>}
    </Panel>
    <Panel title="Resume" sub="These stay in your skills section on every tailored resume. Everything else is chosen for the job and has to fit on one page.">
      <label className="field">Skills that always stay<input key={s.core_skills} defaultValue={s.core_skills} maxLength={200} disabled={!!busy} onBlur={e => {if (e.target.value.trim() !== s.core_skills) save({core_skills: e.target.value.trim()});}}/></label>
    </Panel>
    <p className="small muted">The tracker sheet, email monitor and Mac sync keep running as you set them up. Change them in the classic view’s Settings.</p>
  </div>;
}
