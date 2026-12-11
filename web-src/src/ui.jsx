/* Toast + 通用对话框（Promise 模式），对应原 app.js 的 dialog()/toast()/closeModal() */
import { createContext, useCallback, useContext, useRef, useState } from "react";

const UICtx = createContext(null);
export const useUI = () => useContext(UICtx);

export function UIProvider({ children }) {
  const [toastMsg, setToastMsg] = useState("");
  const [toastOn, setToastOn] = useState(false);
  const toastTimer = useRef(null);
  const [modal, setModal] = useState(null); // {title, body, buttons, resolve}
  const [liveText, setLiveText] = useState("");

  const toast = useCallback(msg => {
    setToastMsg(msg);
    setToastOn(true);
    setLiveText(msg);
    clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToastOn(false), 2600);
  }, []);

  const closeModal = useCallback(() => setModal(null), []);

  // 无按钮查看器（图片放大 / 全屏视频）
  const openModal = useCallback(({ title, body }) => {
    setModal({ title, body, buttons: null, resolve: null });
  }, []);

  // Promise 对话框：buttons = [{label, value, primary}]
  const dialog = useCallback(({ title, body, buttons }) =>
    new Promise(resolve => setModal({ title, body, buttons, resolve })), []);

  const modalOpen = !!modal;

  return (
    <UICtx.Provider value={{ toast, openModal, dialog, closeModal, modalOpen }}>
      {children}
      <div id="toast" className={"toast" + (toastOn ? " show" : "")}
           role="status" aria-live="polite">{toastMsg}</div>
      <div id="liveRegion" className="sr-only" role="status" aria-live="polite">{liveText}</div>
      {modal ? (
        <div id="modal" className="modal" role="dialog" aria-modal="true" aria-labelledby="modalTitle"
             onClick={e => { if (e.target.id === "modal") closeModal(); }}>
          <div className="modal-box">
            <div className="modal-head">
              <span id="modalTitle">{modal.title}</span>
              <button className="modal-close" onClick={closeModal} aria-label="关闭">×</button>
            </div>
            <div id="modalBody" className="modal-body">
              {modal.body}
              {modal.buttons ? (
                <div className="dlg-btns">
                  {modal.buttons.map((b, i) => (
                    <button key={i} className={b.primary ? "primary" : ""}
                            onClick={() => { modal.resolve?.(b.value); closeModal(); }}>
                      {b.label}
                    </button>
                  ))}
                </div>
              ) : null}
            </div>
          </div>
        </div>
      ) : null}
    </UICtx.Provider>
  );
}
