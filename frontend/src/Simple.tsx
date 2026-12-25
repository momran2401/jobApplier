import {useCallback, useEffect, useRef, useState} from 'react';
import {ArrowUpRight, Check, CircleAlert, Link2, LoaderCircle, Moon, Search, Square, Sun, X} from 'lucide-react';
import {ago, api, date, hasToken, labels, matches, Obj, pad, SENT, webLink} from './api';
import {Button, Logo, OutcomeSelect} from './ui';
import {countText, useEveryone, useful} from './screens/Connections';
import {Fresh, useFresh, within} from './screens/Fresh';
import {Profile} from './screens/Profile';
import {SimpleJob, tone} from './screens/SimpleJob';
import {SimpleSettings} from './screens/SimpleSettings';

const NAV = [['jobs', 'Jobs'], ['profile', 'Profile'], ['settings', 'Settings']] as const;
const TABS = [['fresh', 'New postings'], ['decide', 'To decide'], ['saved', 'Saved'], ['applied', 'Applied']] as const;
const OUTCOME_TABS = ['all', 'waiting', 'interview', 'offer', 'rejected', 'withdrawn'];
const EMPTY: Obj = {decide: 'Nothing to decide. Paste a job link above to score it.', saved: 'No saved jobs yet. Open a scored job and choose Apply.', applied: 'Nothing applied to yet.'};
type How = 'one' | 'many' | 'text';
const HOW: [How, string][] = [['one', 'One link'], ['many', 'Several'], ['text', 'Description']];
const UNDO_MS = 7000;
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;
const readTheme = () => {try {return localStorage.getItem('theme') === 'dark' ? 'dark' : 'light';} catch {return 'light';}};

/** Every link in pasted text, whatever surrounds it. */
const linksIn = (text: string) => [...new Set((text.replace(/[,;|]+(?=https?:\/\/|www\.)/gi, ' ').match(/(?:https?:\/\/|\bwww\.)[^\s<>"']+/gi) || [])
  .map(u => u.replace(/[),.;\]]+$/, '')).map(u => /^www\./i.test(u) ? 'https://' + u : u))];
const BATCH = 100;  // links per request, the server's limit

/** Which list a job belongs to. Works for jobs added in the classic view too. */
export function stageOf(j: Obj, progress?: Obj): 'decide' | 'saved' | 'applied' {
  const status = j.status === 'preparing' ? progress?.prior || j.status : j.status;
  if ([...SENT, 'submitting', 'uncertain'].includes(status)) return 'applied';
  if (j.undecided) return 'decide';
  return j.kept || j.package || ['saved', 'advised', 'ready', 'approved'].includes(status) ? 'saved' : 'decide';
}

/** The keyword percentage a row shows: the tailored resume's once there is one. */
const atsOf = (j: Obj): number | null => j.package?.ats?.percent ?? j.ats?.percent ?? null;
const text = (a: string, b: string) => a.localeCompare(b, undefined, {sensitivity: 'base', numeric: true});
/** Compares two values, leaving empty ones at the end whichever way the list runs. */
const byValue = <T,>(get: (j: Obj) => T | null | undefined | '', compare: (a: T, b: T) => number) => (a: Obj, b: Obj) => {
  const x = get(a), y = get(b), noX = x == null || x === '', noY = y == null || y === '';
  return noX || noY ? +noX - +noY : compare(x as T, y as T);
};
const high = (a: number, b: number) => b - a, late = (a: string, b: string) => a < b ? 1 : a > b ? -1 : 0;
const today = () => {const d = new Date(); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;};
const STANDING = ['offer', 'interview', 'waiting', 'rejected', 'withdrawn'];
const standing = (j: Obj) => j.action_required ? -1 : STANDING.indexOf(STANDING.includes(j.status) ? j.status : 'waiting');
const SORTS: Record<string, [string, (a: Obj, b: Obj) => number]> = {
  added: ['Newest added', () => 0],  // the order the server sends
  applied: ['Date applied', byValue(j => j.submitted_at || j.created_at, late)],
  score: ['Match score', byValue(j => j.fit_score, high)],
  ats: ['ATS keywords', byValue(atsOf, high)],
  // some sites put an employer code first: "2100 NVIDIA USA" belongs with NVIDIA
  company: ['Company name', byValue(j => (j.company || '').replace(/^\d{3,}\s+/, ''), text)],
  title: ['Job title', byValue(j => j.title === 'Untitled opportunity' ? '' : j.title, text)],
  deadline: ['Deadline', (a, b) => {const d = today(), past = (j: Obj) => +(!!j.deadline && j.deadline < d);  // soonest first, then passed, then none
    return byValue(j => j.deadline, (x: string, y: string) => past(a) - past(b) || late(y, x))(a, b);}],
  status: ['Status', (a, b) => standing(a) - standing(b)],
};
const SORTS_FOR: Record<string, string[]> = {
  decide: ['added', 'score', 'ats', 'company', 'title', 'deadline'],
  saved: ['added', 'score', 'ats', 'company', 'title', 'deadline'],
  applied: ['added', 'applied', 'score', 'ats', 'company', 'title', 'status'],
};
const readSorts = (): Record<string, string> => {try {return JSON.parse(localStorage.getItem('sorts') || '{}') || {};} catch {return {};}};

export default function Simple() {
  const lastState = useRef('');
  const [state, setState] = useState<Obj | null>(null), [screen, setScreen] = useState('jobs'), [tab, setTab] = useState<string>('fresh');
  const [theme, setTheme] = useState(readTheme), [links, setLinks] = useState(''), [how, setHowState] = useState<How>(() => {try {return HOW.find(([v]) => v === localStorage.getItem('paste'))?.[0] || 'one';} catch {return 'one';}}), [post, setPost] = useState({text: '', url: '', company: '', title: ''}), [query, setQuery] = useState(''), [outcome, setOutcome] = useState('all');
  const [detail, setDetail] = useState<string | null>(null), [busy, setBusy] = useState(''), [notice, setNotice] = useState(''), [error, setError] = useState('');
  const [sorts, setSorts] = useState(readSorts);
  const [removing, setRemoving] = useState<{id: string, name: string}[]>([]);
  const [everyone, setEveryone] = useEveryone();
  const timers = useRef<Record<string, number>>({}), moved = useRef(0);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', theme === 'dark' ? '#13110f' : '#f4efe6');
    try {localStorage.setItem('theme', theme);} catch {/* private mode */}
  }, [theme]);
  const refresh = useCallback(async () => {
    const next = await api('/state'), text = JSON.stringify(next);
    if (text !== lastState.current) {lastState.current = text; setState(next);}
  }, []);
  useEffect(() => {refresh().catch(e => setError(e.message));}, [refresh]);
  const running = !!state && Object.keys(state.progress || {}).length > 0;
  useEffect(() => {
    const id = setInterval(() => {if (hasToken()) refresh().catch(() => {});}, running ? 1000 : 3500);
    return () => clearInterval(id);
  }, [refresh, running]);
  async function run(name: string, action: () => Promise<any>, success?: string) {
    setBusy(name); setError('');
    try {const result = await action(); await refresh(); if (success) setNotice(success); return result;}
    catch (e: any) {setError(e.message);}
    finally {setBusy('');}
  }
  const fresh = useFresh(state ? `${state.discover_last?.at}|${state.jobs.length}` : '');
  useEffect(() => {if (notice) {const id = setTimeout(() => setNotice(''), 5000); return () => clearTimeout(id);}}, [notice]);
  useEffect(() => {document.body.classList.toggle('modal-open', !!detail); return () => document.body.classList.remove('modal-open');}, [detail]);
  useEffect(() => {
    const esc = (e: KeyboardEvent) => {if (e.key === 'Escape') setDetail(null);};
    window.addEventListener('keydown', esc);
    return () => window.removeEventListener('keydown', esc);
  }, []);
  if (!state) return <div className="boot"><div className="boot-core"><img src="/favicon.svg" alt="" className="boot-mark"/><h2>Loading</h2>
    {error ? <p className="error-text">{error}</p> : <LoaderCircle className="spin"/>}</div></div>;

  const many = how === 'many';
  const setHow = (v: How) => {setHowState(v); try {localStorage.setItem('paste', v);} catch {/* private mode */}};
  const found = linksIn(links);
  const add = (text: string) => {
    const urls = linksIn(text);
    if (!urls.length) {setError('No link found. Paste the full address, starting with https://'); return;}
    run('add', async () => {
      const r: Obj = {imported: [], duplicates: [], errors: []};
      for (let i = 0; i < urls.length; i += BATCH) {
        const part = await api('/jobs', 'POST', {urls: urls.slice(i, i + BATCH), mode: 'advisor', analyze: true});
        for (const k of ['imported', 'duplicates', 'errors']) r[k].push(...part[k]);
      }
      setLinks(''); setTab('decide');
      if (r.errors.length) setError(r.errors.map((e: Obj) => `${e.url}: ${e.error}`).join(' '));
      const parts = [r.imported.length && `Scoring ${plural(r.imported.length, 'job')}.`, r.duplicates.length && `${plural(r.duplicates.length, 'link')} already in your list.`].filter(Boolean);
      if (parts.length) setNotice(parts.join(' '));
      if (!r.imported.length && r.duplicates.length === 1) setDetail(r.duplicates[0]);
    });
  };
  const enough = post.text.trim().length >= 200, linkOk = !post.url.trim() || webLink(post.url.trim());
  const addText = () => run('add', async () => {
    const r = await api('/jobs/paste', 'POST', {...post, text: post.text.slice(0, 40000), url: post.url.trim()});
    setPost({text: '', url: '', company: '', title: ''}); setTab('decide');
    if (r.created) setNotice('Scoring 1 job.'); else setDetail(r.id);
  });
  // Deleting is permanent on the server, so it only happens once the Undo button is gone.
  const remove = (j: Obj) => {
    if (justMoved()) return;
    advance(j);
    setRemoving(list => [...list, {id: j.id, name: j.company || 'the job'}]);
    timers.current[j.id] = window.setTimeout(async () => {
      await run('delete', () => api(`/jobs/${j.id}`, 'DELETE'));
      setRemoving(list => list.filter(x => x.id !== j.id));
    }, UNDO_MS);
  };
  const undo = (id: string) => {clearTimeout(timers.current[id]); setRemoving(list => list.filter(x => x.id !== id));};

  const jobs: Obj[] = state.jobs.filter((j: Obj) => !removing.some(r => r.id === j.id));
  const groups: Record<string, Obj[]> = {decide: [], saved: [], applied: []};
  jobs.forEach(j => groups[stageOf(j, state.progress?.[j.id])].push(j));
  const sortOf = (t: string) => SORTS_FOR[t]?.includes(sorts[t]) ? sorts[t] : 'added';  // each list remembers its own
  for (const t of Object.keys(groups)) groups[t].sort(SORTS[sortOf(t)][1]);
  const setSort = (v: string) => {const next = {...sorts, [tab]: v}; setSorts(next); try {localStorage.setItem('sorts', JSON.stringify(next));} catch {/* private mode */}};
  const q = query.trim().toLowerCase();
  const inOutcome = (j: Obj, o: string) => o === 'all' || (o === 'waiting' ? !['interview', 'offer', 'rejected', 'withdrawn'].includes(j.status) : j.status === o);
  const count = (o: string) => groups.applied.filter(j => inOutcome(j, o)).length;
  const only = outcome === 'all' || count(outcome) ? outcome : 'all';  // the last one moved out: show everything again
  const shown = q ? jobs.filter(j => matches(j, q)) : tab === 'applied' ? groups.applied.filter(j => inOutcome(j, only)) : groups[tab] || [];
  const active = jobs.find(j => j.id === detail);
  // Deciding on one job opens the next in the list, wrapping round to any skipped earlier. Ones still being scored wait.
  const nextUp = (j: Obj): Obj | undefined => {
    if (stageOf(j, state.progress?.[j.id]) !== 'decide') return undefined;
    const list = q ? shown : groups.decide, at = list.findIndex(x => x.id === j.id);
    return [...list.slice(at + 1), ...list.slice(0, Math.max(at, 0))].find(x => stageOf(x, state.progress?.[x.id]) === 'decide' && !state.progress?.[x.id]);
  };
  const advance = (j: Obj) => {
    const next = nextUp(j);
    if (next) moved.current = Date.now();
    setDetail(open => open === j.id ? next?.id || null : open);  // closed meanwhile: leave it closed
  };
  const justMoved = () => Date.now() - moved.current < 400;  // the second half of a double click is not a decision on the next job
  const keep = (j: Obj) => {
    if (justMoved()) return;
    run('keep', async () => {await api(`/jobs/${j.id}/keep`, 'POST'); advance(j);}, `${j.company || 'The job'} is under Saved.`);
  };
  const companyOf = (j: Obj) => (state.companies || []).find((c: Obj) => c.id === j.company_id);

  return <div className="app simple">
    <header className="topnav">
      <a className="brand" href="/" aria-label="JobApplier home"><img className="brand-mark" src="/favicon.svg" alt=""/>JobApplier</a>
      <nav>{NAV.map(([id, title]) => <button key={id} className={screen === id ? 'on' : ''} onClick={() => setScreen(id)} aria-current={screen === id ? 'page' : undefined}>{title}
        {id === 'profile' && !state.profile.verified && <i className="dot" title="Profile not verified"/>}</button>)}</nav>
      <div className="iconbar">
        {running && <button className="pill stop" onClick={() => run('stop', () => api('/stop', 'POST'), 'Stopped.')}><Square size={12}/>Stop</button>}
        <button className="round" aria-label={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'} onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}>{theme === 'dark' ? <Sun size={15}/> : <Moon size={15}/>}</button>
      </div>
    </header>

    <main className="main">
      {error && <div className="alert" role="alert"><CircleAlert size={18}/><span>{error}</span><button onClick={() => setError('')} aria-label="Dismiss error"><X size={15}/></button></div>}

      {screen === 'jobs' && <div className="dash">
        <form className="paste" onSubmit={e => {e.preventDefault(); if (how !== 'text') add(links); else if (enough && linkOk) addText();}}>
          <div className="paste-head"><h1><label htmlFor="links">{how === 'text' ? 'Paste a job description' : many ? 'Paste your job links' : 'Paste a job link'}</label></h1>
            <div className="segmented" role="group" aria-label="What to paste">{HOW.map(([v, t]) =>
              <button type="button" key={v} className={how === v ? 'on' : ''} aria-pressed={how === v} onClick={() => {setHow(v); document.getElementById('links')?.focus();}}>{t}</button>)}</div></div>
          {how === 'text' ? <div className="paste-many paste-text">
            <textarea id="links" key="text" autoFocus rows={8} maxLength={40000} value={post.text} disabled={busy === 'add'} placeholder="Copy the whole description from the posting and paste it here." onChange={e => setPost({...post, text: e.target.value})}/>
            <div className="paste-extra">
              <input aria-label="Job link" placeholder="Link, to open it later (optional)" value={post.url} disabled={busy === 'add'} onChange={e => setPost({...post, url: e.target.value})}/>
              <input aria-label="Company" placeholder="Company (optional)" maxLength={200} value={post.company} disabled={busy === 'add'} onChange={e => setPost({...post, company: e.target.value})}/>
              <input aria-label="Job title" placeholder="Job title (optional)" maxLength={200} value={post.title} disabled={busy === 'add'} onChange={e => setPost({...post, title: e.target.value})}/></div>
            <div className="paste-foot"><span className="small muted" aria-live="polite">{!linkOk ? 'The link should start with https://' : post.text.trim() && !enough ? 'That looks too short. Paste the whole description.' : 'For sites the app can’t read. Company and title are found in the text if you leave them empty.'}</span>
              <button className="cream" disabled={!enough || !linkOk || !!busy}>{busy === 'add' ? <LoaderCircle size={15} className="spin"/> : null}Add and score</button></div>
          </div> : many ? <div className="paste-many">
            <textarea id="links" key="many" autoFocus rows={7} value={links} disabled={busy === 'add'} placeholder={'One per line, or separated by commas or spaces.\nhttps://company.com/careers/job/…\nhttps://job-boards.greenhouse.io/…'}
              onChange={e => setLinks(e.target.value)}
              onKeyDown={e => {if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {e.preventDefault(); if (found.length) add(links);}}}
              onPaste={e => {  // each paste lands on its own lines, ready for the next one
                const pasted = linksIn(e.clipboardData.getData('text')), box = e.currentTarget;
                if (!pasted.length || box.selectionStart !== links.length) return;
                e.preventDefault(); setLinks((links.trim() ? links.trimEnd() + '\n' : '') + pasted.join('\n') + '\n');
              }}/>
            <div className="paste-foot"><span className="small muted" aria-live="polite">{found.length ? `${plural(found.length, 'link')} ready` : links.trim() ? 'No links found yet' : 'Nothing starts until you click Analyze.'}</span>
              <div className="row-actions" style={{margin: 0}}>{links.trim() && <button type="button" className="text-link" onClick={() => setLinks('')}>Clear</button>}
                <button className="cream" disabled={!found.length || !!busy}>{busy === 'add' ? <LoaderCircle size={15} className="spin"/> : null}Analyze{found.length > 1 ? ` ${found.length} jobs` : ''}</button></div></div>
          </div> : <div className="paste-box"><Link2 size={18}/>
            <textarea id="links" key="one" autoFocus rows={1} value={links} disabled={busy === 'add'} placeholder="Scoring starts as soon as you paste."
              onChange={e => setLinks(e.target.value)}
              onKeyDown={e => {if (e.key === 'Enter' && !e.shiftKey) {e.preventDefault(); if (links.trim()) add(links);}}}
              onPaste={e => {const text = e.clipboardData.getData('text'); if (!links.trim() && linksIn(text).length) {e.preventDefault(); add(text);}}}/>
            {busy === 'add' ? <LoaderCircle size={18} className="spin"/> : links.trim() && <button className="cream small">Score</button>}</div>}
        </form>

        <section className="board">
          <div className="rule-head">
            <div className="filters" role="tablist">{TABS.map(([id, title]) => <button key={id} role="tab" aria-selected={!q && tab === id} className={!q && tab === id ? 'on' : ''} onClick={() => {setTab(id); setQuery('');}}>{title} <em>{id === 'fresh' ? (fresh.data?.jobs || []).filter((j: Obj) => j.relevant && within(j, '168')).length : groups[id].length}</em></button>)}</div>
            <label className="search"><Search size={14}/><input placeholder="Search name or #number" aria-label="Search all jobs" value={query} onChange={e => setQuery(e.target.value)}/></label>
          </div>
          {!q && groups[tab]?.length > 0 && <div className="list-tools">
            {tab === 'applied' && <div className="outcomes" role="group" aria-label="Filter by status">{OUTCOME_TABS.filter(o => o === 'all' || o === 'waiting' || count(o)).map(o =>
            <button type="button" key={o} className={'link-chip' + (only === o ? ' on' : '')} aria-pressed={only === o} onClick={() => setOutcome(o)}>{({all: 'All', waiting: 'Waiting'} as Obj)[o] || labels[o]} {count(o)}</button>)}</div>}
            <label className="sort-by">Sort by<select value={sortOf(tab)} onChange={e => setSort(e.target.value)}>{SORTS_FOR[tab].map(o => <option key={o} value={o}>{SORTS[o][0]}</option>)}</select></label></div>}
          {!q && tab === 'fresh' ? <Fresh fresh={fresh} companies={state.companies || []} run={run} busy={busy} added={() => setNotice('Scoring it now. It is under To decide.')} everyone={everyone} setEveryone={setEveryone}/> : shown.length === 0 ? <p className="col-empty">{q ? 'No matches.' : EMPTY[tab]}</p> : <div className="rows">{shown.map(j => {
            const p = state.progress?.[j.id], known = useful(fresh.data?.connections?.[j.company], everyone).length, stage = stageOf(j, p), keywords = atsOf(j);
            return <div className="row" key={j.id} role="button" tabIndex={0} onClick={() => setDetail(j.id)} onKeyDown={e => {if (e.key === 'Enter' && e.target === e.currentTarget) setDetail(j.id);}}>
              {p?.operation === 'research' ? <LoaderCircle size={20} className="spin muted"/> : j.fit_score != null
                ? <span className={'score fit-' + tone(j.fit_score)[0]} title={`Match ${j.fit_score} out of 5`}>{j.fit_score.toFixed(1)}</span> : <span className="score none" title="Not scored">–</span>}
              <span className="serif company"><Logo company={companyOf(j)} name={j.company} size={30}/><span>{j.company}<span className="job-no">#{j.number}</span></span></span>
              <span className="row-main"><span className="title">{j.title && j.title !== 'Untitled opportunity' ? j.title : p ? 'Reading the posting' : !webLink(j.url) ? 'Pasted description' : j.url.replace(/^https?:\/\/(www\.)?/, '')}{known > 0 && <span className="tag know">{countText(known)}</span>}</span>
                <span className="sub">{p ? p.detail || p.stage : j.error && !j.fit ? <span className="amber">Couldn’t read this posting. Open to fix.</span> : j.fit?.summary || j.summary || ''}</span></span>
              <span className="row-ats">{keywords != null && <><b>{keywords}%</b> ATS</>}</span>
              <span className="row-end" onClick={e => e.stopPropagation()}>{stage === 'applied' ? SENT.includes(j.status) ? <><OutcomeSelect job={j} run={run} busy={busy}/><span className={'applied-on' + (j.action_required ? ' amber' : '')}>{j.action_required ? 'Reply needed' : `Applied ${date(j.submitted_at || j.created_at)}`}</span></>
                  : <span className={'status s-' + j.status}><i/>{labels[j.status] || j.status}</span>
                : j.fit_score == null && !p ? <button className="pill" disabled={!!busy} onClick={() => run('score', () => api(`/jobs/${j.id}/research`, 'POST'))}>Score</button>
                : !q && sortOf(tab) === 'deadline' && j.deadline ? <span className="small muted">{j.deadline < today() ? 'Closed' : 'Due'} {date(j.deadline)}</span>
                : j.package?.resume || j.package?.letter ? <span className="small muted">{[j.package.resume && 'Resume', j.package.letter && 'letter'].filter(Boolean).join(' + ')}</span>
                : <span className="small muted">{ago(j.created_at)}</span>}</span>
              <ArrowUpRight size={15} className="row-go"/>
            </div>;
          })}</div>}
        </section>
      </div>}
      {screen === 'profile' && <Profile state={state} run={run} busy={busy}/>}
      {screen === 'settings' && <SimpleSettings state={state} run={run} busy={busy} connectionsChanged={fresh.load}/>}
    </main>

    {removing.length > 0 ? <div className="toast" role="status">Deleted {removing[removing.length - 1].name}.<Button onClick={() => undo(removing[removing.length - 1].id)}>Undo</Button></div>
      : notice && <div className="toast" role="status"><Check size={16}/>{notice}<button onClick={() => setNotice('')} aria-label="Dismiss notification"><X size={14}/></button></div>}
    {active && <SimpleJob key={active.id} job={active} stage={stageOf(active, state.progress?.[active.id])} state={state} run={run} busy={busy} error={error} people={fresh.data?.connections?.[active.company]} everyone={everyone} setEveryone={setEveryone} close={() => setDetail(null)} remove={() => remove(active)}
      keep={() => keep(active)} goProfile={() => {setDetail(null); setScreen('profile');}}/>}
  </div>;
}
