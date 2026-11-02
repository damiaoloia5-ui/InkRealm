import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import "./account.css";

type Notice = {
  id: string;
  revision: number;
  kind: string;
  title: string;
  summary: string;
  body_text: string;
  read: boolean;
  published_at: string;
};
type Notices = {
  items: Notice[];
  offline: boolean;
  synced_at?: number;
  configured: boolean;
};
type Group = {
  id: string;
  revision: number;
  name: string;
  purpose: string;
  expires_at: number;
  image?: string;
};
const help = [
  [
    "第一次使用",
    "点“打开创作室” → 建立作品 → 新建章节。书名可以先暂定，不连接 AI 也能写。",
  ],
  [
    "让 AI 帮我写",
    "首页“AI 设置”连接服务 → 创作室“AI 帮我写”。生成后由你决定是否采用，费用以服务商记录为准。",
  ],
  [
    "我的内容保存在哪",
    "内容加密保存在软件文件夹内。导出文件在“资料柜”查看；搬家请复制完整文件夹，并记好解锁密码。",
  ],
  [
    "账号与隐私",
    "登录不会自动上传小说，不登录也能写。账号密码与本机资料库密码分别管理。",
  ],
  [
    "遇到问题",
    "先保存作品，再到“隐私与反馈”描述问题。发送前检查预览，勿附密码、密钥或未授权作品。",
  ],
];

export default function MessageCenter() {
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState("notices");
  const [notices, setNotices] = useState<Notices>();
  const [selected, setSelected] = useState<Notice>();
  const [groups, setGroups] = useState<Group[]>([]);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [dismissed, setDismissed] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const entry = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    let alive = true;
    const refresh = () => {
      void api<Notices>("/cloud/notices/refresh", "POST")
        .then((value) => {
          if (alive) setNotices(value);
        })
        .catch(() => {});
    };
    void api<Notices>("/cloud/notices")
      .then((value) => {
        if (alive) setNotices(value);
      })
      .catch(() => {});
    const start = window.setTimeout(refresh, 1500);
    const timer = window.setInterval(
      refresh,
      (15 + Math.random() * 5) * 60 * 1000,
    );
    return () => {
      alive = false;
      clearTimeout(start);
      clearInterval(timer);
    };
  }, []);
  useEffect(() => {
    if (open) dialog.current?.showModal();
  }, [open]);
  useEffect(() => {
    if (!groups.length) return;
    const timer = window.setTimeout(
      () => {
        setGroups([]);
        setMessage("群码已到标注有效期，请重新获取。");
      },
      Math.min(
        2147483647,
        Math.max(
          0,
          Math.min(...groups.map((group) => group.expires_at)) * 1000 -
            Date.now(),
        ),
      ),
    );
    return () => clearTimeout(timer);
  }, [groups]);
  const unread = notices?.items.filter((item) => !item.read).length || 0;
  const important = notices?.items.find(
    (item) => !item.read && ["important", "maintenance"].includes(item.kind),
  );
  async function refresh() {
    setBusy(true);
    setMessage("");
    setSelected(undefined);
    try {
      setNotices(await api<Notices>("/cloud/notices/refresh", "POST"));
    } catch (error) {
      setMessage(String(error));
    } finally {
      setBusy(false);
    }
  }
  async function loadGroups() {
    setBusy(true);
    setMessage("");
    setGroups([]);
    try {
      const result = await api<{ items: Group[] }>("/cloud/community");
      const loaded: Group[] = [];
      for (const group of result.items) {
        if (group.expires_at * 1000 <= Date.now()) continue;
        const image = await api<{ image_base64: string }>(
          `/cloud/community/${encodeURIComponent(group.id)}/${group.revision}/image`,
        );
        loaded.push({
          ...group,
          image: "data:image/png;base64," + image.image_base64,
        });
      }
      setGroups(loaded);
      if (!loaded.length)
        setMessage("群入口正在更新，暂时没有可用群码，请稍后刷新。");
    } catch (error) {
      setMessage(String(error));
    } finally {
      setBusy(false);
    }
  }
  function close() {
    dialog.current?.close();
    setOpen(false);
    setGroups([]);
    setMessage("");
    entry.current?.focus();
  }
  return (
    <>
      <button
        className="message-entry"
        ref={entry}
        onClick={() => setOpen(true)}
      >
        消息与帮助{unread ? ` · ${unread}` : ""}
      </button>
      {important && !dismissed && (
        <aside className="service-notice">
          <button
            onClick={() => {
              setTab("notices");
              setOpen(true);
            }}
          >
            {important.title}
          </button>
          <button aria-label="暂时收起通知" onClick={() => setDismissed(true)}>
            ×
          </button>
        </aside>
      )}
      {open && (
        <dialog
          className="account-dialog"
          ref={dialog}
          onCancel={(event) => {
            event.preventDefault();
            close();
          }}
        >
          <header>
            <h2>消息与帮助</h2>
            <button onClick={close}>关闭</button>
          </header>
          <nav className="account-actions" aria-label="消息与帮助栏目">
            {[
              ["notices", "官方公告"],
              ["community", "加入交流群"],
              ["help", "使用指引"],
            ].map(([id, label]) => (
              <button
                key={id}
                aria-pressed={tab === id}
                onClick={() => {
                  setTab(id);
                  setMessage("");
                  if (id === "community") void loadGroups();
                }}
              >
                {label}
              </button>
            ))}
          </nav>
          {tab === "notices" && (
            <section>
              <p>
                公告不会自动弹窗打断写作。
                <button disabled={busy} onClick={() => void refresh()}>
                  刷新公告
                </button>
              </p>
              {notices?.offline && (
                <p>
                  当前为本机缓存，撤回或更正可能尚未同步。
                  {notices.synced_at
                    ? `上次同步：${new Date(notices.synced_at * 1000).toLocaleString()}`
                    : "还没有同步记录。"}
                </p>
              )}
              {!notices?.configured && <p>公告服务尚未开放。</p>}
              {notices?.configured && !notices.items.length && (
                <p>暂时没有公告。</p>
              )}
              {notices?.items.map((item) => (
                <article key={item.id} className="notice-card">
                  <button
                    onClick={async () => {
                      setSelected(item);
                      try {
                        await api("/cloud/notices/read", "POST", {
                          notice_id: item.id,
                        });
                        setNotices((old) =>
                          old
                            ? {
                                ...old,
                                items: old.items.map((n) =>
                                  n.id === item.id ? { ...n, read: true } : n,
                                ),
                              }
                            : old,
                        );
                      } catch (error) {
                        setMessage(String(error));
                      }
                    }}
                  >
                    {item.read ? "" : "未读 · "}
                    {item.title}
                  </button>
                  <p>{item.summary}</p>
                  <small>{new Date(item.published_at).toLocaleString()}</small>
                </article>
              ))}
              {selected && (
                <article className="notice-body">
                  <h3>{selected.title}</h3>
                  <p>{selected.body_text}</p>
                </article>
              )}
            </section>
          )}
          {tab === "community" && (
            <section>
              <h3>交流写作与软件使用</h3>
              <p>
                用手机微信扫描当前群码。能否加入以微信实际提示为准；过期或群满时，请刷新或尝试备用群。
              </p>
              <button disabled={busy} onClick={() => void loadGroups()}>
                重新获取群码
              </button>
              {groups.map((group, index) => (
                <article key={group.id}>
                  <h4>
                    {group.name}
                    {index ? "（备用）" : ""}
                  </h4>
                  <p>{group.purpose}</p>
                  <img
                    className="group-image"
                    src={group.image}
                    alt={`${group.name}当前群码`}
                  />
                  <p>
                    管理员标注到期：
                    {new Date(group.expires_at * 1000).toLocaleString()}
                  </p>
                </article>
              ))}
            </section>
          )}
          {tab === "help" && (
            <section>
              {help.map(([title, text]) => (
                <details key={title}>
                  <summary>{title}</summary>
                  <p>{text}</p>
                </details>
              ))}
            </section>
          )}
          <p role="status">{busy ? "正在获取…" : message}</p>
        </dialog>
      )}
    </>
  );
}
