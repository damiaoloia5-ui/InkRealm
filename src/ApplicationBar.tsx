import { useEffect, useRef } from "react";
import { ChevronDown, Feather } from "lucide-react";
import StorageShelf from "./StorageShelf";
import AccountPanel from "./AccountPanel";
import MessageCenter from "./MessageCenter";
import PrivacyPanel from "./PrivacyPanel";
import UpdatePanel from "./UpdatePanel";

export default function ApplicationBar({
  canRestart,
}: {
  canRestart: boolean;
}) {
  const menu = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const dismiss = (event: PointerEvent | KeyboardEvent) => {
      if (document.querySelector("dialog[open], .modal-scrim")) return;
      if (event instanceof KeyboardEvent) {
        if (event.key !== "Escape" || event.isComposing) return;
        if (menu.current?.open) {
          menu.current.open = false;
          menu.current.querySelector("summary")?.focus();
        }
      } else if (
        !menu.current?.contains(event.target as Node) &&
        menu.current
      ) {
        menu.current.open = false;
      }
    };
    document.addEventListener("pointerdown", dismiss);
    document.addEventListener("keydown", dismiss);
    return () => {
      document.removeEventListener("pointerdown", dismiss);
      document.removeEventListener("keydown", dismiss);
    };
  }, []);
  return (
    <header className="application-bar" aria-label="墨境公共操作">
      <span className="application-signature">
        <Feather size={15} /> 墨境 <small>故事在这里发生</small>
      </span>
      <div className="application-actions">
        <StorageShelf />
        <details className="application-menu" ref={menu}>
          <summary>
            墨境菜单 <ChevronDown size={14} />
          </summary>
          <div className="application-menu-items">
            <span className="application-menu-caption">账号、消息与支持</span>
            <AccountPanel />
            <MessageCenter />
            <UpdatePanel canRestart={canRestart} />
            <PrivacyPanel />
          </div>
        </details>
      </div>
    </header>
  );
}
