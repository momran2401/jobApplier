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

export function SimpleSettings({state, run, busy}: PanelProps) {
  const s = state.settings, caps = state.capabilities;
  const save = (changes: Record<string, unknown>) => run('settings', () => api('/settings', 'PUT', changes), 'Saved.');
  const ready = s.provider === 'ollama' || (s.provider === 'codex' ? caps.codex : caps.anthropic_key);
  return <div className="page narrow">
    <PageHead title="Settings"/>
    <ViewSwitch view="new" run={run} busy={busy}/>
    <Panel title="AI connection" sub="Used to read postings, score them and write your resume and letters.">
      <div className="form-grid">
        <label className="field">Provider<select disabled={!!busy} value={s.provider} onChange={e => save({provider: e.target.value, model: ({anthropic: 'claude-sonnet-5-5', codex: 'default'} as Record<string, string>)[e.target.value] || s.fallback_model})}>
          <option value="codex">ChatGPT · Codex (Plus login)</option><option value="anthropic">Claude · API key</option><option value="ollama">Ollama · Local</option></select></label>
        {s.provider !== 'ollama' && <label className="field">Effort<select disabled={!!busy} value={s.effort} onChange={e => save({effort: e.target.value})}>
          <option value="low">Low · fastest</option><option value="medium">Medium</option><option value="high">High · most careful</option></select></label>}
      </div>
      <p className={'small ' + (ready ? 'ok-text' : 'warn-text')}>{ready ? 'Connected.' : s.provider === 'codex' ? 'Codex is not installed on this Mac.' : 'Add your API key in the classic view’s Settings.'}</p>
    </Panel>
    <p className="small muted">The tracker sheet, email monitor and Mac sync keep running as you set them up. Change them in the classic view’s Settings.</p>
  </div>;
}
