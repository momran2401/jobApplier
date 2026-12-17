import {useEffect, useState} from 'react';
import {LoaderCircle} from 'lucide-react';
import {api, setToken} from './api';
import Classic from './Classic';
import Simple from './Simple';

/** Picks the view saved in Settings: the new one by default, or the classic one with every feature. */
export default function App() {
  const [view, setView] = useState(''), [error, setError] = useState('');
  useEffect(() => {
    api('/bootstrap').then(b => {setToken(b.token); return api('/state');}).then(s => setView(s.settings.ui_view === 'classic' ? 'classic' : 'new')).catch(e => setError(e.message));
  }, []);
  if (!view) return <div className="boot"><div className="boot-core"><img src="/favicon.svg" alt="" className="boot-mark"/><h2>Loading</h2>
    {error ? <p className="error-text">{error}</p> : <LoaderCircle className="spin"/>}</div></div>;
  return view === 'classic' ? <Classic/> : <Simple/>;
}
