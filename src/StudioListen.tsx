import { useEffect, useMemo, useRef, useState } from "react";
import { paragraphs, useWorksheet } from "./authorTools";
import {
  hash,
  studioBase,
  uid,
  type Chapter,
  type StudioState,
} from "./studio";
import PlainError from "./PlainError";

type Mark = {
  id: string;
  chapter: string;
  title: string;
  source_hash: string;
  quote: string;
  note: string;
  resolved: boolean;
};
export default function StudioListen({
  state,
  chapter,
  text,
  onBusy,
  onEdit,
}: {
  state: StudioState;
  chapter?: Chapter;
  text: string;
  onBusy: (v: boolean) => void;
  onEdit: () => void;
}) {
  const sheet = useWorksheet<{ marks: Mark[] }>(
    studioBase(state.project),
    "reading",
    { marks: [] },
    onBusy,
  );
  const chunks = useMemo(() => paragraphs(text), [text]);
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([]);
  const [voice, setVoice] = useState("");
  const [rate, setRate] = useState(1);
  const [index, setIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [paused, setPaused] = useState(false);
  const [error, setError] = useState("");
  const [source, setSource] = useState<{ text: string; hash: string }>();
  const generation = useRef(0);
  const utterance = useRef<SpeechSynthesisUtterance | null>(null);
  const reading = useRef<HTMLDivElement>(null);
  const supported = typeof window.speechSynthesis !== "undefined";
  const marks = sheet.value.marks.filter((m) => m.chapter === chapter?.id);
  useEffect(() => {
    let cancelled = false;
    void hash(text)
      .then((value) => {
        if (!cancelled) setSource({ text, hash: value });
      })
      .catch(() => {
        if (!cancelled)
          setError("暂时无法定位这份正文，请重新打开章节后再标记。");
      });
    return () => {
      cancelled = true;
    };
  }, [text]);
  useEffect(() => {
    if (!supported) return;
    const synth = window.speechSynthesis;
    const update = () =>
      setVoices(synth.getVoices().filter((v) => v.localService));
    update();
    synth.addEventListener("voiceschanged", update);
    return () => synth.removeEventListener("voiceschanged", update);
  }, [supported]);
  useEffect(() => {
    const stop = () => {
      generation.current++;
      if (supported) window.speechSynthesis.cancel();
      setPlaying(false);
      setPaused(false);
    };
    const hide = () => {
      if (document.hidden) stop();
    };
    stop();
    setIndex(0);
    document.addEventListener("visibilitychange", hide);
    return () => {
      stop();
      utterance.current = null;
      document.removeEventListener("visibilitychange", hide);
    };
  }, [text, chapter?.id, supported]);
  useEffect(() => {
    reading.current
      ?.querySelector('[aria-current="true"]')
      ?.scrollIntoView({ block: "nearest" });
  }, [index]);
  function stop() {
    generation.current++;
    if (supported) window.speechSynthesis.cancel();
    utterance.current = null;
    setPlaying(false);
    setPaused(false);
  }
  function start(position: number) {
    stop();
    setError("");
    setIndex(position);
    if (!supported || !voices.length || !chunks[position]) return;
    const current = generation.current;
    const chosen =
      voices.find((v) => v.voiceURI === voice) ??
      voices.find((v) => /^zh/i.test(v.lang)) ??
      voices[0];
    function speak(at: number) {
      if (current !== generation.current) return;
      if (at >= chunks.length) {
        setPlaying(false);
        utterance.current = null;
        return;
      }
      setIndex(at);
      setPlaying(true);
      const next = new SpeechSynthesisUtterance(chunks[at]);
      next.voice = chosen;
      next.lang = chosen.lang;
      next.rate = rate;
      next.onend = () => speak(at + 1);
      next.onerror = () => {
        if (current === generation.current) {
          setError("本机朗读中断，请换一个声音或重新播放。");
          setPlaying(false);
          setPaused(false);
        }
      };
      utterance.current = next;
      window.speechSynthesis.speak(next);
    }
    speak(position);
  }
  function mark() {
    if (
      !chapter ||
      !chunks[index] ||
      sheet.value.marks.length >= 100 ||
      source?.text !== text
    )
      return;
    sheet.change({
      marks: [
        ...sheet.value.marks,
        {
          id: uid(),
          chapter: chapter.id,
          title: chapter.title,
          source_hash: source.hash,
          quote: chunks[index],
          note: "这里需要再读一遍",
          resolved: false,
        },
      ],
    });
  }
  return (
    <section className="studio-panel author-tools" {...sheet.handlers}>
      <h2>听书校稿</h2>
      <p>左侧选一章，点播放；听到不顺的地方就标记。</p>
      {(sheet.error || error) && <PlainError error={sheet.error || error} />}
      {sheet.error && (
        <button disabled={sheet.saving} onClick={() => void sheet.reload()}>
          重新读取（放弃本页未保存修改）
        </button>
      )}
      {sheet.notice && <p role="status">{sheet.notice}</p>}
      {!supported || !voices.length ? (
        <p role="status">
          {supported
            ? "尚未找到本机朗读声音。请在 Windows 语言设置中安装语音；仍可阅读并标记问题。"
            : "当前窗口不支持朗读，仍可阅读并标记问题。"}
        </p>
      ) : null}
      <div className="author-actions">
        <label>
          朗读声音
          <select
            disabled={playing}
            value={voice}
            onChange={(e) => setVoice(e.target.value)}
          >
            <option value="">优先中文声音</option>
            {voices.map((v) => (
              <option key={v.voiceURI} value={v.voiceURI}>
                {v.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          语速
          <select
            disabled={playing}
            value={rate}
            onChange={(e) => setRate(Number(e.target.value))}
          >
            {[0.75, 1, 1.25, 1.5].map((v) => (
              <option key={v} value={v}>
                {v} 倍
              </option>
            ))}
          </select>
        </label>
        <button
          disabled={!chunks.length || !voices.length || playing}
          onClick={() => start(index)}
        >
          播放
        </button>
        <button
          disabled={!playing}
          onClick={() => {
            if (paused) window.speechSynthesis.resume();
            else window.speechSynthesis.pause();
            setPaused(!paused);
          }}
        >
          {paused ? "继续播放" : "暂停"}
        </button>
        <button disabled={!playing} onClick={stop}>
          停止
        </button>
        <button
          disabled={
            !chunks.length ||
            !sheet.loaded ||
            source?.text !== text ||
            sheet.saving ||
            sheet.value.marks.length >= 100
          }
          onClick={() => void mark()}
        >
          标记这一段
        </button>
      </div>
      <p>
        {chapter?.title ?? "还没有选择章节"} ·{" "}
        {chunks.length
          ? `${index + 1} / ${chunks.length} 段`
          : "暂无可朗读正文"}{" "}
        · 仅使用本机声音
      </p>
      <div ref={reading} className="author-reading" aria-label="朗读正文">
        {chunks
          .slice(Math.max(0, index - 10), index + 30)
          .map((part, offset) => {
            const at = Math.max(0, index - 10) + offset;
            return (
              <button
                key={at}
                aria-current={index === at}
                onClick={() => {
                  if (playing) start(at);
                  else setIndex(at);
                }}
              >
                {part}
              </button>
            );
          })}
      </div>
      <div className="author-actions">
        <button
          disabled={index <= 0}
          onClick={() => {
            stop();
            setIndex(Math.max(0, index - 20));
          }}
        >
          向前翻
        </button>
        <button
          disabled={index + 20 >= chunks.length}
          onClick={() => {
            stop();
            setIndex(index + 20);
          }}
        >
          向后翻
        </button>
      </div>
      <fieldset disabled={!sheet.loaded || sheet.saving}>
        <legend>这章的校稿标记</legend>
        {marks.length === 0 && (
          <p>还没有标记。其他章节的标记会随章节切换显示。</p>
        )}
        {marks.map((mark) => (
          <div key={mark.id} className="author-card">
            <blockquote>{mark.quote}</blockquote>
            <small>保留标记时的原文；正文修改后请重新核对。</small>
            <label>
              要改什么
              <input
                maxLength={500}
                value={mark.note}
                onChange={(e) =>
                  sheet.change({
                    marks: sheet.value.marks.map((m) =>
                      m.id === mark.id ? { ...m, note: e.target.value } : m,
                    ),
                  })
                }
              />
            </label>
            <label>
              <input
                type="checkbox"
                checked={mark.resolved}
                onChange={(e) =>
                  sheet.change({
                    marks: sheet.value.marks.map((m) =>
                      m.id === mark.id
                        ? { ...m, resolved: e.target.checked }
                        : m,
                    ),
                  })
                }
              />
              已处理
            </label>
            <button
              onClick={() =>
                sheet.change({
                  marks: sheet.value.marks.filter(
                    (item) => item.id !== mark.id,
                  ),
                })
              }
            >
              删除此标记
            </button>
          </div>
        ))}
        <button disabled={!sheet.dirty} onClick={() => void sheet.save()}>
          保存校稿标记
        </button>
      </fieldset>
      <button
        disabled={sheet.dirty || sheet.saving || !chapter}
        onClick={() => {
          stop();
          onEdit();
        }}
      >
        回正文修改
      </button>
    </section>
  );
}
