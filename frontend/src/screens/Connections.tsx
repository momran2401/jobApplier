import {useEffect, useState} from 'react';
import {FileUp, Users} from 'lucide-react';
import {api, Obj, PanelProps, Run} from '../api';
import {Button, Panel} from '../ui';

const month = (day: string) => day ? new Date(day.slice(0, 10) + 'T12:00:00').toLocaleDateString(undefined, {month: 'long', year: 'numeric'}) : '';

/** The people worth asking: students, interns and people missing from your latest file only show when asked for. */
export const useful = (people: Obj[] | undefined, everyone: boolean) => (people || []).filter(p => everyone || (p.kind !== 'student' && !p.missing));

/** The "show everyone" switch, remembered on this Mac. */
export function useEveryone(): [boolean, (v: boolean) => void] {
  const [on, setOn] = useState(() => {try {return localStorage.getItem('everyone') === '1';} catch {return false;}});
  return [on, v => {setOn(v); try {localStorage.setItem('everyone', v ? '1' : '');} catch {/* private mode */}}];
}

export const EveryoneSwitch = ({on, set}: {on: boolean, set: (v: boolean) => void}) =>
  <label className="check"><input type="checkbox" checked={on} onChange={e => set(e.target.checked)}/>Show students, interns and former connections</label>;

export const countText = (n: number) => `${n} connection${n === 1 ? '' : 's'}`;

export function PeopleList({people}: {people: Obj[]}) {
  return <ul className="people-list">{people.map(p => <li key={p.url || p.name}>
    {p.url ? <a href={p.url} target="_blank" rel="noreferrer">{p.name || 'Profile'}</a> : <b>{p.name}</b>}
    <span>{p.position || 'Title unknown'}</span>
    {p.listed_as && <span className="muted">at {p.listed_as}</span>}
    <small className="muted">{p.missing ? 'not in your latest file' : p.details_at ? `${p.edited ? 'you added this' : 'as of'} ${month(p.details_at)}` : ''}</small></li>)}</ul>;
}

/** A count that opens into names and titles. */
export function KnownHere({people}: {people: Obj[]}) {
  const [open, setOpen] = useState(false);
  if (!people.length) return null;
  return <><button type="button" className="tag know" aria-expanded={open} onClick={() => setOpen(!open)}><Users size={11}/>{countText(people.length)}</button>{open && <PeopleList people={people}/>}</>;
}

function importNote(r: Obj) {
  if (r.older_file) return 'That file is older than the last one, so it only filled gaps.';
  return `Merged. ${r.new} new, ${r.hidden} no longer listed and hidden.` + (r.details ? ` ${r.updated} titles or companies updated.` : ' This file has no companies or titles, so the saved ones stay.');
}

export function ConnectionsUpload({run, busy, has, done}: {run: Run, busy: string, has: boolean, done?: () => void}) {
  const [note, setNote] = useState('');
  return <><label className="btn file-btn"><FileUp size={14}/>{has ? 'Add a newer file' : 'Upload Connections.csv'}<input type="file" accept=".csv,.zip" disabled={!!busy} onChange={e => {
    const file = e.target.files?.[0]; e.target.value = '';
    if (file) {const f = new FormData(); f.append('file', file); run('connections', async () => {
      await api('/connections').catch(() => {throw new Error('Quit and reopen JobApplier first. The version still running would replace your saved companies and titles.');});
      setNote(importNote(await api('/networking/connections', 'POST', f))); done?.();}, 'Connections merged.');}}}/></label>
    {note && <p className="small muted" role="status">{note}</p>}</>;
}

/** Fill in where someone works, since LinkedIn's file no longer says. */
function PersonRow({p, run, busy, done}: {p: Obj, run: Run, busy: string, done: () => void}) {
  const [edit, setEdit] = useState(false), [company, setCompany] = useState(p.company), [position, setPosition] = useState(p.position);
  const save = () => run('person', async () => {await api('/connections', 'PATCH', {url: p.url, company, position}); setEdit(false); done();}, 'Saved.');
  return <li>{p.url ? <a href={p.url} target="_blank" rel="noreferrer">{p.name || 'Profile'}</a> : <b>{p.name}</b>}
    {edit ? <form className="person-edit" onSubmit={e => {e.preventDefault(); save();}}><input autoFocus aria-label="Company" placeholder="Company" maxLength={160} value={company} onChange={e => setCompany(e.target.value)}/><input aria-label="Job title" placeholder="Job title" maxLength={160} value={position} onChange={e => setPosition(e.target.value)}/>
      <Button disabled={!!busy}>Save</Button><button type="button" className="text-link" onClick={() => setEdit(false)}>Cancel</button></form>
      : <><span>{[p.position || 'Title unknown', p.company || 'company unknown'].join(', ')}</span><small className="muted">{p.missing ? 'not in your latest file' : p.details_at ? `${p.edited ? 'you added this' : 'as of'} ${month(p.details_at)}` : ''}</small>
        {p.url && <button type="button" className="text-link" onClick={() => setEdit(true)}>Edit</button>}</>}</li>;
}

export function ConnectionsPanel({run, busy}: PanelProps) {
  const [text, setText] = useState(''), [unknown, setUnknown] = useState(false), [data, setData] = useState<Obj | null>(null), [n, setN] = useState(0), [old, setOld] = useState(false);
  useEffect(() => {
    let live = true;
    const id = setTimeout(() => api(`/connections?q=${encodeURIComponent(text)}&unknown=${unknown}`).then(d => {if (live) {setData(d); setOld(false);}}).catch(() => live && setOld(true)), 200);
    return () => {live = false; clearTimeout(id);};
  }, [text, unknown, n]);
  const again = () => setN(x => x + 1), looking = !!text.trim() || unknown;
  if (old) return <Panel title="LinkedIn connections"><p className="small muted">Quit and reopen JobApplier to use this.</p></Panel>;
  return <Panel title="LinkedIn connections" sub="People you know show up beside each job at their company. They come only from the file you add. The app doesn’t look anyone up.">
    <p className="small muted">{data?.info ? `${data.info.count.toLocaleString()} connections, last updated ${new Date(data.info.imported_at).toLocaleDateString()}. ` : ''}In LinkedIn, go to Settings → Data privacy → Get a copy of your data → Connections, then choose the zip or Connections.csv here. Since December 2026 that file has no companies or titles, so the ones already saved are kept.</p>
    <div className="row-actions"><ConnectionsUpload run={run} busy={busy} has={!!data?.info} done={again}/></div>
    {data?.info && <><div className="outcomes"><input className="fresh-filter" placeholder="Find someone to see or fix their details" aria-label="Search connections" value={text} onChange={e => setText(e.target.value)}/>
      <label className="check" style={{margin: 0}}><input type="checkbox" checked={unknown} onChange={e => setUnknown(e.target.checked)}/>Company unknown</label></div>
      {looking && <ul className="people-list">{data.people.map((p: Obj) => <PersonRow key={(p.url || p.name) + p.company + p.position} p={p} run={run} busy={busy} done={again}/>)}</ul>}
      {looking && <p className="small muted">{data.total > data.people.length ? `Showing ${data.people.length} of ${data.total}. Type a name to narrow it.` : !data.total ? 'No matches.' : ''}</p>}</>}
  </Panel>;
}
