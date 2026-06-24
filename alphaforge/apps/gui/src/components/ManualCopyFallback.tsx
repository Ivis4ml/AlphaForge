// 复制失败时的手动兜底：把文本放进自动选中的只读 textarea，用户用系统快捷键复制。
import React, { useEffect, useRef } from 'react';

const ManualCopyFallback: React.FC<{
  text: string;
  subtitle?: string;
  ariaLabel?: string;
  onClose?: () => void;
}> = ({ text, subtitle, ariaLabel, onClose }) => {
  const ref = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const ta = ref.current;
    if (!ta) return;
    ta.focus();
    ta.select();
  }, [text]);
  return (
    <div className="manual-copy" role="dialog" aria-label={ariaLabel || '手动复制'}>
      <div className="manual-copy-head">
        <span>{subtitle || '自动复制不可用，已选中文本，请用系统快捷键复制。'}</span>
        {onClose && <button className="btn-ghost" onClick={onClose} aria-label="关闭">✕</button>}
      </div>
      <textarea ref={ref} className="manual-copy-text mono" readOnly value={text}
                onKeyDown={(e) => { if (e.key === 'Escape' && onClose) onClose(); }} />
    </div>
  );
};

export default ManualCopyFallback;
