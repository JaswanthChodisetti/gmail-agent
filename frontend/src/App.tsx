import { Routes, Route } from 'react-router-dom';
import { Layout } from './components/Layout';
import { Overview } from './pages/Overview';
import { Emails } from './pages/Emails';
import { EmailDetail } from './pages/EmailDetail';
import { Deadlines } from './pages/Deadlines';
import { Tasks } from './pages/Tasks';
import { Companies } from './pages/Companies';
import { Settings } from './pages/Settings';
import './index.css';

function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/overview" element={<Overview />} />
        <Route path="/emails" element={<Emails />} />
        <Route path="/emails/:id" element={<EmailDetail />} />
        <Route path="/deadlines" element={<Deadlines />} />
        <Route path="/tasks" element={<Tasks />} />
        <Route path="/companies" element={<Companies />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="/" element={<Overview />} />
      </Route>
    </Routes>
  );
}

export default App;