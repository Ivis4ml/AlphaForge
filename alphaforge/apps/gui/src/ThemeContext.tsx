import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { applyTheme, getStoredTheme, type ThemeMode } from './theme';

interface ThemeCtx {
  mode: ThemeMode;
  /** 实际生效的浅 / 深（auto 解析后），变化时触发全局重渲染，使图表重取颜色 */
  effective: 'light' | 'dark';
  setMode: (m: ThemeMode) => void;
}

const Ctx = createContext<ThemeCtx>({ mode: 'auto', effective: 'dark', setMode: () => {} });

function resolveEffective(mode: ThemeMode): 'light' | 'dark' {
  if (mode !== 'auto') return mode;
  if (typeof matchMedia === 'undefined') return 'light';
  return matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

export const ThemeProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [mode, setModeState] = useState<ThemeMode>(() => getStoredTheme());
  const [effective, setEffective] = useState<'light' | 'dark'>(() => resolveEffective(getStoredTheme()));

  const setMode = useCallback((m: ThemeMode) => {
    applyTheme(m);
    setModeState(m);
    setEffective(resolveEffective(m));
  }, []);

  // 首次挂载即应用
  useEffect(() => {
    applyTheme(mode);
    setEffective(resolveEffective(mode));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // auto 模式下监听系统主题切换
  useEffect(() => {
    if (typeof matchMedia === 'undefined') return;
    const mq = matchMedia('(prefers-color-scheme: dark)');
    const onChange = () => {
      if (mode === 'auto') {
        applyTheme('auto');
        setEffective(resolveEffective('auto'));
      }
    };
    mq.addEventListener?.('change', onChange);
    return () => mq.removeEventListener?.('change', onChange);
  }, [mode]);

  const value = useMemo(() => ({ mode, effective, setMode }), [mode, effective, setMode]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
};

export function useTheme(): ThemeCtx {
  return useContext(Ctx);
}
