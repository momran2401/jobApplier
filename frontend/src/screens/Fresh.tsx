import {useCallback, useEffect, useState} from 'react';
import {LoaderCircle, Plus, Radar} from 'lucide-react';
import {ago, api, date, Obj, Run} from '../api';
import {Logo} from '../ui';
import {EveryoneSwitch, KnownHere, useful} from './Connections';

const WINDOWS = [['24', 'Last 24 hours'], ['48', 'Last 48 hours'], ['168', 'New this week'], ['all', 'All']] as const;
const SOURCES: Obj = {greenhouse: 'Greenhouse', lever: 'Lever', ashby: 'Ashby', simplify: 'Simplify'};
const SOURCE_HELP: Obj = {greenhouse: 'The day the company first published it on Greenhouse.', lever: 'The day the company created it on Lever.',
  ashby: 'The day the company published it on Ashby.', simplify: 'The day Simplify listed it. The company gives no date the app can read.'};
const RULES: Obj = {citizenship: ['Citizens only', 'The posting asks for U.S. citizenship.'], clearance: ['Clearance needed', 'The posting asks for a security clearance, or being able to get one. That needs U.S. citizenship.'],
  clearance_possible: ['Clearance possible', 'The posting says some teams or programs need a clearance.'], us_person: ['U.S. Person', 'Open to green card holders.']};
const LEVELS: Obj = {high: 'High', medium: 'Medium', low: 'Low'};
const PAGE = 60;

/** Why the free screen ranked a job where it did, in one line. */
function why(j: Obj) {
  if (j.requires.includes('citizenship')) return 'asks for U.S. citizenship';
  if (j.requires.includes('clearance')) return 'asks for a security clearance';
  if (j.graduation) return `graduation date: “${j.graduation}”`;
  const named = j.skills.slice(0, 5).join(', ') + (j.skills.length > 5 ? ` and ${j.skills.length - 5} more` : '');
  if (j.title_only) return 'title only' + (named ? `: ${named}` : '');
  return named || 'names none of your skills';
}

/** The new postings, loaded apart from the main state because the list is long. */
export function useFresh(stamp: string) {
  const [data, setData] = useState<Obj | null>(null), [problem, setProblem] = useState('');
  const load = useCallback(() => api('/fresh').then(d => {
    if (!d.ai) return setProblem('JobApplier was updated. Quit and reopen it to see the new postings.');  // new screens, old program
    setData(d); setProblem(d.connections ? '' : 'JobApplier was updated. Quit and reopen it to see who you know at each company.');
  }).catch(() => setProblem('Could not load the new postings. If you just updated JobApplier, restart it.')), []);
  useEffect(() => {load();}, [load, stamp]);
  useEffect(() => {const id = setInterval(load, 60000); return () => clearInterval(id);}, [load]);  // the daily scan can finish while this is open
  return {data, problem, load};
}

export const within = (j: Obj, hours: string) => hours === 'all' || (j.hours != null && j.hours <= +hours);

function dayName(day: string) {
  if (!day) return 'Posting date unknown';
  const gap = Math.round((new Date(new Date().toDateString()).getTime() - new Date(day + 'T00:00:00').getTime()) / 86400000);
  return gap <= 0 ? 'Today' : gap === 1 ? 'Yesterday' : new Date(day + 'T12:00:00').toLocaleDateString(undefined, {weekday: 'long', month: 'short', day: 'numeric'});
}

export function Fresh({fresh, companies, run, busy, added, everyone, setEveryone}: {fresh: ReturnType<typeof useFresh>, companies: Obj[], run: Run, busy: string, added: () => void, everyone: boolean, setEveryone: (v: boolean) => void}) {
  const {data, problem, load} = fresh;
  const [hours, setHours] = useState('168'), [all, setAll] = useState(false), [text, setText] = useState(''), [pick, setPick] = useState(''), [limit, setLimit] = useState(PAGE);
  const jobs: Obj[] = data?.jobs || [], inWindow = jobs.filter(j => within(j, hours)), hidden = inWindow.filter(j => !j.relevant).length;
  const words = text.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const known = (j: Obj) => useful(data?.connections?.[j.company], everyone);
  const picked = (j: Obj, p: string) => p === 'know' ? known(j).length > 0 : p === 'worth' ? j.worth : p === 'high' ? j.level === 'high' : true;
  const base = inWindow.filter(j => all || j.relevant), ai = data?.ai;
  const shown = base.filter(j => picked(j, pick) && words.every(w => `${j.company} ${j.title} ${j.location} ${j.field}`.toLowerCase().includes(w)));
  const last = data?.last;
  const scan = () => run('discover', async () => {const r = await api('/discover', 'POST'); await load(); if (r.errors.length) throw new Error('Some sources could not be read. ' + r.errors.join(' '));}, 'Scan finished.');
  const add = (j: Obj) => run('fresh:' + j.id, async () => {
    const r = await api('/jobs', 'POST', {urls: [j.url], mode: 'advisor', analyze: true});
    if (r.errors.length) throw new Error(r.errors[0].error);
    await load(); added();
  });
  const dismiss = (j: Obj) => run('fresh:' + j.id, async () => {await api('/discover/dismiss', 'POST', {url: j.url}); await load();});

  return <>
    <div className="outcomes fresh-bar" role="group" aria-label="Posted within">{WINDOWS.map(([v, t]) =>
      <button type="button" key={v} className={'link-chip' + (hours === v ? ' on' : '')} aria-pressed={hours === v} onClick={() => {setHours(v); setLimit(PAGE);}}>{t} {jobs.filter(j => (all || j.relevant) && within(j, v)).length}</button>)}
      <input className="fresh-filter" placeholder="Filter by role, company or place" aria-label="Filter new postings" value={text} onChange={e => {setText(e.target.value); setLimit(PAGE);}}/>
      <button type="button" className="pill" disabled={!!busy} onClick={scan}>{busy === 'discover' ? <LoaderCircle size={13} className="spin"/> : <Radar size={13}/>}{busy === 'discover' ? 'Scanning' : 'Scan now'}</button></div>
    <div className="outcomes fresh-picks" role="group" aria-label="Fit">{([['', 'All fits'], ['high', 'High likely fit'], ['worth', 'Worth applying'], ['know', 'Someone I know']] as const).map(([v, t]) =>
      <button type="button" key={v} className={'link-chip' + (pick === v ? ' on' : '')} aria-pressed={pick === v} onClick={() => {setPick(v); setLimit(PAGE);}}>{t} {base.filter(j => picked(j, v)).length}</button>)}
      {ai && <span className="small muted">{ai.running ? 'The AI is checking the best new ones now. ' : ''}{ai.limit ? `AI checks used today: ${ai.used} of ${ai.limit}.` : 'Daily AI checks are off.'}</span>}</div>
    {ai?.error && <div className="hint warn">The last AI check stopped: {ai.error}</div>}
    <div className="fresh-note small muted"><span>{last ? `Last scan ${ago(last.at)}.` : 'No scan yet. Click Scan now.'}</span>
      {(hidden > 0 || all) && <label className="check"><input type="checkbox" checked={all} onChange={e => setAll(e.target.checked)}/>Show {hidden} that don’t fit (other fields, terms, countries or degrees)</label>}
      {data?.connections && <EveryoneSwitch on={everyone} set={setEveryone}/>}</div>
    {problem && <div className="hint warn">{problem}</div>}
    {!data ? !problem && <p className="col-empty">Loading</p> : shown.length === 0 ? <p className="col-empty">{words.length ? 'No matches.' : pick === 'worth' ? 'Nothing here yet. Jobs the daily AI check scores 4 or higher show up here.' : !jobs.length ? 'Nothing found yet.' : 'Nothing posted in this window.'}</p> : <div className="rows fresh">{shown.slice(0, limit).map((j, i) => <div key={j.id}>
      {(!i || shown[i - 1].day !== j.day) && <h3 className="fresh-day">{dayName(j.day)}</h3>}
      <div className="row">
        <span className="serif company"><Logo company={companies.find(c => c.id === j.company_id)} name={j.company} size={30}/><span>{j.company}</span></span>
        <span className="row-main"><a className="title" href={j.url} target="_blank" rel="noreferrer">{j.title}</a>
          <span className="sub">{j.location || 'Location not listed'}</span>
          <span className="fresh-fit" title="Likely fit is a free guess from the skills the posting names. The AI score is the real check.">
            {j.fit ? <><b className={'fit-level ' + (j.worth ? 'high' : 'low')}>AI score {j.fit.score.toFixed(1)}</b> {j.fit.hard_stops.length ? j.fit.hard_stops[0] : j.fit.summary}</>
              : <><b className={'fit-level ' + j.level}>{LEVELS[j.level]} likely fit</b> {why(j)}</>}</span>
          <span className="fresh-tags">{j.field && <span className={'tag' + (j.rank === 1 ? ' key' : '')}>{j.field}</span>}
            {!j.relevant && <span className="tag">{j.left_out}</span>}
            {j.applied_recently && <span className="tag amber" title={`You applied to ${j.company} on ${date(j.applied_recently)}.`}>applied recently</span>}
            {j.requires.map((r: string) => <span key={r} className={'tag' + (['citizenship', 'clearance'].includes(r) ? ' amber' : '')} title={RULES[r]?.[1]}>{RULES[r]?.[0] || r}</span>)}
            {!j.checked && !j.requires.length && <span className="tag faint" title="The app could not read this posting’s text, so look for citizenship or clearance rules yourself.">citizenship not checked</span>}
            {!j.degree && <span className="tag faint" title="Neither the feed nor the posting says which degrees it is for.">degree not listed</span>}
            {j.us == null && <span className="tag faint">country unclear</span>}
            {j.repost_of && <span className="tag amber" title={`The same title was listed under another link, first seen ${j.repost_of}.`}>reposted</span>}
            <KnownHere people={known(j)}/></span></span>
        <span className="fresh-date" title={SOURCE_HELP[j.date_source] || 'No source gives a posting date.'}>{j.posted_at ? <><b>{j.hours < 48 ? ago(j.posted_at) : date(j.posted_at)}</b><small>{SOURCES[j.date_source]}</small></> : <b>Unknown</b>}</span>
        <span className="row-actions" style={{margin: 0}}><button className="pill" disabled={!!busy} onClick={() => add(j)}>{busy === 'fresh:' + j.id ? <LoaderCircle size={12} className="spin"/> : <Plus size={12}/>}{j.fit ? 'Add' : 'Score'}</button>
          <button className="text-link" disabled={!!busy} onClick={() => dismiss(j)}>Dismiss</button></span>
      </div></div>)}
      {shown.length > limit && <button type="button" className="pill fresh-more" onClick={() => setLimit(limit + PAGE)}>Show more ({shown.length - limit} left)</button>}</div>}
  </>;
}
