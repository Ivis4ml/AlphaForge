import React, { useEffect, useState } from 'react';
import { Routes, Route, useLocation } from 'react-router-dom';
import Sidebar from './components/Sidebar';
import StatusBar from './components/StatusBar';
import HelpAssistant from './components/HelpAssistant';
import ThemeToggle from './components/ThemeToggle';
import ErrorBoundary from './components/ErrorBoundary';
import AgentLab from './views/AgentLab';
import AgentRun from './views/AgentRun';
import Dashboard from './views/Dashboard';
import DataQualityView from './views/DataQuality';
import FactorLibrary from './views/FactorLibrary';
import Backtest from './views/Backtest';
import Experiments from './views/Experiments';
import AblationView from './views/Ablation';
import DiscoveryView from './views/Discovery';
import SearchAgentView from './views/SearchAgent';
import GovernanceView from './views/Governance';
import FactorComboView from './views/FactorComboView';
import Toolkit from './views/Toolkit';
import { getRuns } from './api';
import { color } from './theme';
import { useTheme } from './ThemeContext';

const ROUTE_TITLES: Record<string, string> = {
  '/': '研究 Agent',
  '/pipeline': '全链路流水线',
  '/toolkit': '统一底座',
  '/runs': '运行管理',
  '/data-quality': '数据质量',
  '/factors': '因子库',
  '/backtest': '回测',
  '/experiments': '四实验',
  '/ablation': '消融对比',
  '/discovery': '因子发现',
  '/factor-combo': '组合构建（GRPO）',
  '/agent': '搜寻 Agent',
  '/governance': '治理',
};

const App: React.FC = () => {
  const [runId, setRunId] = useState<string>('');
  const [navOpen, setNavOpen] = useState<boolean>(() => localStorage.getItem('mfa-nav') !== 'closed');
  const location = useLocation();
  const { effective } = useTheme();

  const toggleNav = () => setNavOpen((o) => {
    const next = !o;
    localStorage.setItem('mfa-nav', next ? 'open' : 'closed');
    return next;
  });

  // 默认选择最近一次「全链路/发现」运行（非 ReAct）供流水线与深入分析使用；ReAct 由首页自管。
  useEffect(() => {
    getRuns().then((rs) => {
      const r = rs.find((x) => x.kind !== 'react') ?? rs[0];
      if (r) setRunId((cur) => cur || r.run_id);
    });
  }, []);

  const title = ROUTE_TITLES[location.pathname] ?? 'AlphaForge';
  const PRIMARY_PATHS = ['/', '/pipeline', '/toolkit', '/runs'];
  const isDeep = !PRIMARY_PATHS.includes(location.pathname);
  const hideRun = ['/', '/toolkit'].includes(location.pathname);

  return (
    <div style={{ display: 'flex', minHeight: '100vh', background: color.bg }}>
      {navOpen && <Sidebar />}
      <div style={{ flex: 1, display: 'flex', flexDirection: 'column', minWidth: 0 }}>
        {/* 瘦身顶栏：折叠按钮 + 标题 + 面包屑 + 主题切换 */}
        <header
          className="material"
          style={{
            position: 'sticky', top: 0, zIndex: 30, height: 'var(--header-h)',
            borderBottom: `0.5px solid ${color.border}`,
            display: 'flex', alignItems: 'center', padding: '0 16px 0 14px',
            justifyContent: 'space-between', flexShrink: 0,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <button className="nav-toggle" onClick={toggleNav} title={navOpen ? '收起侧栏' : '展开侧栏'} aria-label="toggle sidebar">
              {navOpen ? '⟨' : '☰'}
            </button>
            <div style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}>
              {isDeep && <span className="crumb">深入分析<span className="crumb-sep">/</span></span>}
              <span style={{ fontSize: 16, fontWeight: 600, letterSpacing: '-0.02em', color: color.text }}>{title}</span>
            </div>
          </div>
          <ThemeToggle />
        </header>

        {/* 全局状态条：运行 / 口径 / 粒度 / LLM */}
        <div style={{ position: 'sticky', top: 'var(--header-h)', zIndex: 29, flexShrink: 0 }}>
          <StatusBar runId={runId} onSelect={setRunId} hideRun={hideRun} />
        </div>

        {/* 内容区：key={effective} 在浅 / 深切换时重挂载，使 ECharts 重取主题色 */}
        <main key={effective} style={{ flex: 1, minWidth: 0 }}>
          <ErrorBoundary>
            <Routes>
              <Route path="/" element={<AgentLab />} />
              <Route path="/pipeline" element={<AgentRun runId={runId} onRunChange={setRunId} />} />
              <Route path="/runs" element={<Dashboard runId={runId} onRunChange={setRunId} />} />
              <Route path="/data-quality" element={<DataQualityView runId={runId} />} />
              <Route path="/factors" element={<FactorLibrary runId={runId} />} />
              <Route path="/backtest" element={<Backtest runId={runId} />} />
              <Route path="/experiments" element={<Experiments runId={runId} />} />
              <Route path="/ablation" element={<AblationView runId={runId} />} />
              <Route path="/discovery" element={<DiscoveryView runId={runId} />} />
              <Route path="/factor-combo" element={<FactorComboView runId={runId} />} />
              <Route path="/agent" element={<SearchAgentView runId={runId} />} />
              <Route path="/governance" element={<GovernanceView runId={runId} />} />
              <Route path="/toolkit" element={<Toolkit />} />
            </Routes>
          </ErrorBoundary>
        </main>
      </div>
      <HelpAssistant context={title} runId={hideRun ? '' : runId} view={location.pathname} />
    </div>
  );
};

export default App;
