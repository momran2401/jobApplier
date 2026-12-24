import {useState} from 'react';
import {ArrowUp, Check, CircleAlert, Download, ExternalLink, FileText, Plus, RefreshCw, Sparkles, Trash2, X} from 'lucide-react';
import {api, date, Obj, PanelProps, SENT, webLink} from '../api';
import {Button, Logo, OutcomeSelect, Progress} from '../ui';
import {countText, EveryoneSwitch, PeopleList, useful} from './Connections';
import {FitPanel, LetterPanel} from './JobDetail';
import {Reconnect} from './SimpleSettings';

/** Colour and wording of a 1 to 5 score. It informs; you decide. */
export const tone = (score: number) => score >= 4 ? ['apply', 'Strong match'] : score >= 3 ? ['consider', 'Partial match'] : ['skip', 'Weak match'];

type Props = PanelProps & {job: Obj, stage: 'decide' | 'saved' | 'applied', error: string, people?: Obj[], everyone: boolean, setEveryone: (v: boolean) => void, close: () => void, remove: () => void, kept: () => void, goProfile: () => void};

/** One job in the simple view: the score and a yes or no, then the resume and letter once it is a yes. */
export function SimpleJob({job, stage, state, run, busy, error, people, everyone, setEveryone, close, remove, kept, goProfile}: Props) {
  const [copied, setCopied] = useState('');
  const progress = state.progress?.[job.id], working = !!progress, p = job.package, f = job.fit;
  const company = (state.companies || []).find((c: Obj) => c.id === job.company_id);
  const verified = !!state.profile.verified, known = useful(people, everyone);
  const copy = (key: string, text: string) => {navigator.clipboard.writeText(text).then(() => {setCopied(key); setTimeout(() => setCopied(''), 2000);}).catch(() => {});};
  const warnings = [...new Set<string>([...(f?.hard_stops || []), ...(job.fit_flags || [])])];
  const ats = p?.ats || job.ats;
  return <div className="overlay drawer-overlay" onClick={close}>
    <section className="drawer" role="dialog" aria-modal="true" aria-label={job.title || 'Job'} onClick={e => e.stopPropagation()}>
      <header className="drawer-head">
        <Logo company={company} name={job.company} size={48}/>
        <div><h2>{job.title && job.title !== 'Untitled opportunity' ? job.title : working ? 'Reading the posting' : 'Untitled role'}</h2><p><span className="job-no">#{job.number}</span> {job.company}{job.location ? ' · ' + job.location : ''}{job.deadline ? ` · closes ${job.deadline}` : ''}</p></div>
        <button className="icon-btn" onClick={close} aria-label="Close"><X size={19}/></button>
      </header>

      <div className="drawer-body">
        {error && <div className="hint warn" role="alert"><CircleAlert size={16}/><span>{error}</span></div>}
        {progress && <Progress p={progress}/>}
        {job.error && !working && <div className="hint warn"><CircleAlert size={16}/><span>{job.error}</span></div>}
        {['closed', 'expired'].includes(job.posting_status) && <div className="hint warn"><CircleAlert size={16}/><span>This posting looks {job.posting_status}. Check the page before spending time on it.</span></div>}
        {job.action_required && <div className="hint warn"><CircleAlert size={16}/><span>{job.action_required.message}{job.action_required.link && <> · <a href={job.action_required.link} target="_blank" rel="noreferrer">Open email</a></>}</span></div>}

        {f?.score != null && <div className="sub-panel verdict">
          <div className="verdict-num"><b className={'fit-' + tone(f.score)[0]}>{f.score.toFixed(1)}</b><span>out of 5</span></div>
          <div><h3>{tone(f.score)[1]}</h3><p>{f.summary}</p>
            {ats && <p className="small muted">{p?.ats ? 'Your tailored resume' : 'Your resume as it is now'} has {ats.percent}% of this posting’s keywords.</p>}
            <Scores f={f} run={run}/>
            {!working && <button type="button" className="text-link score-again" disabled={!!busy} title="The score only changes if your profile or the posting did, or an AI that couldn’t answer now can." onClick={() => run('score', () => api(`/jobs/${job.id}/score`, 'POST'))}><RefreshCw size={12}/>Score again</button>}</div></div>}

        {!working && f?.score == null && <div className="sub-panel">
          <h3>{job.error || f?.error ? 'Paste the job description' : 'Not scored yet'}</h3>
          <p className="sub-text">Some sites block apps from reading their pages. Copy the description from the posting and paste it here.</p>
          <PasteBox job={job} run={run} busy={busy}/>
          {webLink(job.url) && <div className="row-actions"><Button disabled={!!busy} onClick={() => run('score', () => api(`/jobs/${job.id}/research`, 'POST'))}>{job.error ? 'Try reading the page again' : 'Read the page and score'}</Button></div>}</div>}
        {!working && f?.score != null && stage !== 'applied' && <details className="sub-panel collapsible"><summary><h3>Wrong or missing description?</h3></summary>
          <p className="sub-text">If the page was misread, paste the real description. The job is scored again from it.</p><PasteBox job={job} run={run} busy={busy}/></details>}

        {warnings.length > 0 && <div className="sub-panel warn-panel"><h3>Check before applying</h3><ul>{warnings.map(w => <li key={w}>{w}</li>)}</ul></div>}

        {!!people?.length && <div className="sub-panel"><h3>{known.length ? `${countText(known.length)} at ${job.company}` : `Only students or former connections at ${job.company}`}</h3>
          {known.length > 0 && <PeopleList people={known}/>}
          {(everyone || known.length < people.length) && <EveryoneSwitch on={everyone} set={setEveryone}/>}</div>}

        {stage !== 'decide' && <>
          {(stage === 'saved' || p?.resume) && <ResumePanel job={job} p={p} state={state} run={run} busy={busy} working={working} verified={verified} locked={stage === 'applied'} goProfile={goProfile}/>}
          <LetterPanel job={job} p={p} run={run} busy={busy} locked={working} running={progress?.operation === 'letter'} verified={verified} copied={copied} copy={copy}
            intro="Only if you need one. Three or four short paragraphs about what you’ve actually done, written to sound like you."/>
        </>}

        {f && <details className="sub-panel collapsible" open={stage === 'decide'}><summary><h3>Why this score</h3></summary><div className="plain-fit"><FitPanel f={f}/></div></details>}
        {stage === 'decide' && ats && <Keywords a={ats}/>}
      </div>

      <footer className="drawer-foot">
        {stage === 'decide' ? <>
          <Button disabled={working} title={working ? 'Wait until the posting is read' : undefined} onClick={remove}><Trash2 size={14}/>Don’t apply</Button>
          <div className="row-actions">{webLink(job.url) && <a className="btn" href={job.url} target="_blank" rel="noreferrer">Open posting <ExternalLink size={13}/></a>}
            <Button primary disabled={working || !!busy} onClick={() => run('keep', async () => {await api(`/jobs/${job.id}/keep`, 'POST'); kept();})}><Check size={15}/>Apply</Button></div></>
        : stage === 'saved' ? <>
          <Button disabled={working} onClick={remove}><Trash2 size={14}/>Delete</Button>
          <div className="row-actions">{webLink(job.application_url || job.url) && <a className="btn" href={job.application_url || job.url} target="_blank" rel="noreferrer">Open posting <ExternalLink size={13}/></a>}
            <Button primary disabled={working || !!busy} onClick={() => run('applied', () => api(`/jobs/${job.id}/applied`, 'POST'), 'Marked as applied.')}><Check size={15}/>Mark as applied</Button></div></>
        : <><div className="row-actions">{SENT.includes(job.status) && <OutcomeSelect job={job} run={run} busy={busy}/>}<span className="small muted">Applied {date(job.submitted_at || job.created_at)}</span></div>{webLink(job.portal_url || job.url) && <a className="btn" href={job.portal_url || job.url} target="_blank" rel="noreferrer">Open posting <ExternalLink size={13}/></a>}</>}
      </footer>
    </section>
  </div>;
}

const AI_KEY: Record<string, string> = {ChatGPT: 'codex', Claude: 'claude', Gemini: 'gemini'};

/** The description pasted by hand, scored in place of whatever the page gave. */
function PasteBox({job, run, busy}: {job: Obj, run: PanelProps['run'], busy: string}) {
  const [text, setText] = useState('');
  const short = text.trim().length < 200;
  return <><textarea rows={7} maxLength={40000} value={text} onChange={e => setText(e.target.value)} aria-label="Job description" placeholder="Paste the full job description"/>
    {text.trim() && <div className="row-actions"><Button primary disabled={!!busy || short} onClick={() => run('describe', () => api(`/jobs/${job.id}/describe`, 'POST', {text: text.slice(0, 40000)}))}>Score this description</Button>{short && <span className="small muted">Paste the whole description.</span>}</div>}</>;
}

/** What each AI gave, when more than one was asked. The big number is their average. */
function Scores({f, run}: {f: Obj, run: PanelProps['run']}) {
  const s: Obj[] = f.scores || [], answered = s.filter(x => x.score != null);
  if (!s.length) return null;
  return <div className="ai-scores"><p className="small muted">{answered.length > 1 ? `Average of ${answered.length} AIs` : `Scored by ${answered[0]?.name || 'one AI'} only`}</p>
    {s.map(x => <div key={x.name}><span>{x.name}</span>{x.score != null ? <b className={'fit-' + tone(x.score)[0]} title={x.summary}>{x.score.toFixed(1)}</b> : <span className="small amber">Not counted. {x.error}{/signed in|organization/i.test(x.error) && AI_KEY[x.name] && <> <Reconnect provider={AI_KEY[x.name]} run={run}/></>}</span>}</div>)}</div>;
}

/** The posting's keywords. With `add`, the missing ones can be picked and put on the resume. */
function Keywords({a, add, disabled, other = []}: {a: Obj, add?: (skills: string[]) => void, disabled?: boolean, other?: Obj[]}) {
  const [picked, setPicked] = useState<string[]>([]);
  const odd = (k: string) => other.find(o => o.term === k);
  const missing: string[] = [...a.addable, ...a.gaps], sure = a.addable.filter((k: string) => !odd(k));
  const chosen = picked.filter(k => missing.includes(k)), claims = chosen.filter(k => a.gaps.includes(k));
  const pick = (k: string) => setPicked(chosen.includes(k) ? chosen.filter(x => x !== k) : [...chosen, k]);
  const chip = (k: string, kind: string) => <button type="button" key={k} disabled={disabled} className={kind + (chosen.includes(k) ? ' picked' : '')} aria-pressed={chosen.includes(k)} onClick={() => pick(k)}>{chosen.includes(k) ? <Check size={11}/> : <Plus size={11}/>}{k}</button>;
  if (add) return <div className="sub-panel keywords"><h3>Posting keywords · {a.found.length} of {a.total}</h3>
    <div className="skill-cloud">{a.found.map((k: string) => <span key={k} className="has"><Check size={11}/>{k}</span>)}{a.addable.map((k: string) => chip(k, 'can'))}{a.gaps.map((k: string) => chip(k, 'no'))}</div>
    {missing.length > 0 && <>
      <p className="sub-text">{a.addable.length > 0 && <><span className="amber">Amber</span> is in your profile but not on this resume. </>}{a.gaps.length > 0 && 'Dashed isn’t in your profile. '}Click the ones you want.</p>
      {other.filter(o => a.addable.includes(o.term)).map(o => <p className="sub-text" key={o.term}><b>{o.term}</b> was left off because it may mean something else here: {o.posting} in the posting, {o.profile} in your profile. Click it if you want it anyway.</p>)}
      {claims.length > 0 && <p className="sub-text amber">Adding {claims.join(', ')} says you have {claims.length === 1 ? 'it' : 'them'}. {claims.length === 1 ? 'It' : 'They'} will be saved to your profile too.</p>}
      <div className="row-actions">{chosen.length > 0 ? <><Button primary disabled={disabled} onClick={() => {add(chosen); setPicked([]);}}><Plus size={14}/>Add {chosen.length} to my resume</Button><button type="button" className="text-link" onClick={() => setPicked([])}>Clear</button></>
        : sure.length > 0 && <Button primary disabled={disabled} onClick={() => add(sure)}><Plus size={14}/>Add {sure.length === 1 ? sure[0] : `all ${sure.length} amber ones`}</Button>}</div></>}</div>;
  return <div className="sub-panel keywords"><h3>Posting keywords · {a.found.length} of {a.total}</h3>
    <div className="skill-cloud">{a.found.map((k: string) => <span key={k} className="has"><Check size={11}/>{k}</span>)}{a.addable.map((k: string) => <span key={k} className="can">{k}</span>)}{a.gaps.map((k: string) => <span key={k} className="no">{k}</span>)}</div>
    {a.addable.length > 0 && <p className="sub-text"><span className="amber">Amber</span> is in your profile but not on the resume.</p>}
    {a.gaps.length > 0 && <p className="sub-text">Dashed isn’t in your profile. You can add any of these once you’ve tailored a resume.</p>}</div>;
}

/** Ask for any change to the tailored resume in your own words. */
function ChangeBox({chat, send, disabled, working}: {chat: Obj[], send: (text: string) => Promise<unknown>, disabled: boolean, working: boolean}) {
  const [text, setText] = useState('');
  const go = () => {const t = text.trim(); if (t && !disabled) send(t).then(() => setText(''));};
  return <div className="sub-panel change-box"><h3>Change something</h3>
    {chat.length === 0 && <p className="sub-text">Say it however you like. “Put FPGA and Verilog first.” “I’ve used LabVIEW, add it.” “Make the LiDAR bullet about testing.”</p>}
    {chat.slice(-4).map(c => <div className="turn" key={c.at}><p className="you">{c.you}</p><p>{c.app}</p></div>)}
    <div className="ask"><textarea rows={2} maxLength={2000} value={text} aria-label="What to change on the resume" placeholder="What should change on this resume?" onChange={e => setText(e.target.value)}
      onKeyDown={e => {if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {e.preventDefault(); go();}}}/>
      <button type="button" className="cream round-send" aria-label="Send" disabled={disabled || !text.trim()} onClick={go}><ArrowUp size={16}/></button></div>
    {working && <p className="small muted" aria-live="polite">Working on it. The PDF updates when it’s done.</p>}</div>;
}

/** Everything you want on the resume, chosen before it is written: one run instead of tailor, add, tailor again. */
function PickFirst({a, must, skipped, disabled, tailor}: {a: Obj, must: string[], skipped: string[], disabled: boolean, tailor: (choices: Obj) => void}) {
  const [on, setOn] = useState<string[]>(() => [...a.addable.filter((k: string) => !skipped.includes(k)), ...a.gaps.filter((k: string) => must.includes(k))]);
  const [text, setText] = useState('');
  const claims = on.filter(k => a.gaps.includes(k));
  const chip = (k: string, kind: string) => <button type="button" key={k} disabled={disabled} className={kind + (on.includes(k) ? ' picked' : '')} aria-pressed={on.includes(k)} onClick={() => setOn(on.includes(k) ? on.filter(x => x !== k) : [...on, k])}>{on.includes(k) ? <Check size={11}/> : <Plus size={11}/>}{k}</button>;
  return <div className="sub-panel keywords"><h3><FileText size={16}/>Resume for this job</h3>
    <p className="sub-text">Pick what should be on it, then tailor once. One page, your facts only.</p>
    {a.found.length > 0 && <div className="pick-group"><h4>Already on your resume</h4><div className="skill-cloud">{a.found.map((k: string) => <span key={k} className="has"><Check size={11}/>{k}</span>)}</div></div>}
    {a.addable.length > 0 && <div className="pick-group"><h4>In your profile, will be added</h4><div className="skill-cloud">{a.addable.map((k: string) => chip(k, 'can'))}</div></div>}
    {a.gaps.length > 0 && <div className="pick-group"><h4>Not in your profile. Click any you have</h4><div className="skill-cloud">{a.gaps.map((k: string) => chip(k, 'no'))}</div>
      {claims.length > 0 && <p className="sub-text amber">You’re saying you have {claims.join(', ')}. {claims.length === 1 ? 'It' : 'They'} will be saved to your profile too.</p>}</div>}
    <label className="field">Anything else? (optional)<textarea rows={2} maxLength={2000} value={text} disabled={disabled} placeholder="“Lead with the FPGA work.” “I’ve also used LabVIEW.”" onChange={e => setText(e.target.value)}/></label>
    <div className="row-actions"><Button primary disabled={disabled} onClick={() => tailor({add: on, skip: a.addable.filter((k: string) => !on.includes(k)), text: text.trim()})}><Sparkles size={15}/>Tailor my resume</Button></div></div>;
}

function ResumePanel({job, p, state, run, busy, working, verified, locked, goProfile}: PanelProps & {job: Obj, p?: Obj, working: boolean, verified: boolean, locked: boolean, goProfile: () => void}) {
  const r = p?.resume, a = p?.ats, bullets: Obj[] = p?.bullets || [], projects: Obj[] = p?.projects || [];
  const tailor = () => run('resume', () => api(`/jobs/${job.id}/resume`, 'POST'));
  const revise = (body: Obj) => run('revise', () => api(`/jobs/${job.id}/revise`, 'POST', body));
  const toggle = (id: string) => run('bullets', () => api(`/jobs/${job.id}/bullets`, 'POST', {on: bullets.filter(b => b.id === id ? !b.on : b.on).map(b => b.id)}));
  const showProject = (id: string) => run('projects', () => api(`/jobs/${job.id}/projects`, 'POST', {on: projects.filter(x => x.id === id ? !x.on : x.on).map(x => x.id)}));
  const onlyProject = projects.filter(x => x.on).length === 1, noRoom = projects.filter(x => x.on && !x.placed).map(x => x.name);
  if (!r && verified && job.ats?.total) return <PickFirst a={job.ats} must={job.must_skills || []} skipped={job.skip_skills || []} disabled={!!busy || working} tailor={choices => run('resume', () => api(`/jobs/${job.id}/resume`, 'POST', choices))}/>;
  if (!r) return <div className="sub-panel letter-empty"><span className="empty-orb"><FileText size={22}/></span><h3>Resume for this job</h3>
    <p className="sub-text">Picks the skills that matter here and rewords your bullets with the posting’s terms. One page, your facts only.</p>
    {verified ? <Button primary disabled={!!busy || working} onClick={tailor}><Sparkles size={15}/>Tailor my resume</Button>
      : <Button onClick={goProfile}>Verify your profile first</Button>}</div>;
  const pdf = `/api/jobs/${job.id}/resume.pdf?v=${r.sha256?.slice(0, 8)}`;  // the server names the file
  const old = !p?.resume_at;  // made in the classic view, before the one-page rule was enforced
  return <><div className="sub-panel"><div className="sub-head"><h3><FileText size={16}/>Resume</h3><div className="row-actions" style={{margin: 0}}>
      <a className="btn" href={pdf} target="_blank" rel="noreferrer">Open PDF <ExternalLink size={13}/></a>
      <a className="btn" href={pdf} download><Download size={13}/>Download</a>
      {!locked && <Button primary={old} disabled={!!busy || working} onClick={tailor}><Sparkles size={13}/>Tailor again</Button>}</div></div>
    {old && <div className="hint warn"><CircleAlert size={16}/><span>This is an older version ({r.pages} page{r.pages === 1 ? '' : 's'}). Tailor again to get the one-page version.</span></div>}
    {!old && <p>{p?.tailoring_summary}</p>}
    <div className="metric-row"><span><b>{r.pages}</b>page{r.pages === 1 ? '' : 's'}</span>{a && <span><b>{a.before}% → {a.percent}%</b>ATS keywords, before and after</span>}</div>
    {!old && p?.left_out_skills?.length > 0 && <p className="sub-text">From your own resume, no room for: {p.left_out_skills.join(', ')}. Ask below if you want one of them back.</p>}
    {r.warning && <div className="hint warn">{r.warning}</div>}</div>
    {!old && projects.length > 0 && <div className="sub-panel"><h3>Projects</h3><p className="sub-text">Picked for this job from the Project Bank in your profile. Tick others to swap them. The PDF updates right away.</p>
      {noRoom.length > 0 && <div className="hint warn"><CircleAlert size={16}/><span>No room on one page for {noRoom.join(', ')}. Untick another project to make space.</span></div>}
      {projects.map(x => <label className={'change' + (x.on ? '' : ' off')} key={x.id}><input type="checkbox" checked={x.on} disabled={!!busy || working || locked || x.on && onlyProject} onChange={() => showProject(x.id)}/>
        <span><b>{x.name}</b>{x.on && (x.text || []).map((t: string) => <span className="new" key={t}>{t}</span>)}</span></label>)}</div>}
    {bullets.length > 0 && <div className="sub-panel"><h3>Reworded bullets</h3><p className="sub-text">Untick one to keep your own wording. The PDF updates right away.</p>
      {bullets.map(b => <label className={'change' + (b.on ? '' : ' off')} key={b.id}><input type="checkbox" checked={b.on} disabled={!!busy || working || locked} onChange={() => toggle(b.id)}/>
        <span><span className="new">{b.after}</span><span className="old">Yours: {b.before}</span></span></label>)}</div>}
    {a && <Keywords a={a} other={p?.other_meaning} disabled={!!busy || working} add={old || locked ? undefined : skills => revise({add: skills})}/>}
    {!old && !locked && <ChangeBox chat={p?.chat || []} send={text => Promise.resolve(revise({text}))} disabled={!!busy || working} working={working}/>}</>;
}
