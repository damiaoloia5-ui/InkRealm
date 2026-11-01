import PlainError from "./PlainError";
import { useEffect, useState } from "react";
import { api } from "./api";

export type BoundEvaluation = {
  study_id: string;
  sample_id: string;
  attempt: number;
};
type Plan = {
  plan: {
    experiment_id: string;
    model: string;
    task_type: string;
    attempts_per_sample: number;
    samples: {
      id: string;
      document_id: string;
      version_id: string;
      split: string;
    }[];
  };
  generation_bindings: BoundEvaluation[];
  outcomes: { sample_id: string; attempt: number }[];
};

export default function StudioEvaluationBinding({
  base,
  source,
  task,
  value,
  disabled,
  onChange,
}: {
  base: string;
  source: { document_id: string; version_id: string };
  task: string;
  value?: BoundEvaluation;
  disabled: boolean;
  onChange: (
    binding?: BoundEvaluation,
    profile?: string,
    model?: string,
  ) => void;
}) {
  const [studies, setStudies] = useState<{ id: string; title: string }[]>([]);
  const [study, setStudy] = useState("");
  const [report, setReport] = useState<Plan>();
  const [slot, setSlot] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    api<typeof studies>(base + "/evaluations")
      .then((result) => {
        if (active) setStudies(result);
      })
      .catch((e) => {
        if (active) setError(String(e));
      });
    return () => {
      active = false;
    };
  }, [base]);
  useEffect(() => {
    let active = true;
    if (study)
      api<Plan>(`${base}/evaluations/${study}`)
        .then((result) => {
          if (active) setReport(result);
        })
        .catch((e) => {
          if (active) setError(String(e));
        });
    return () => {
      active = false;
    };
  }, [base, study]);
  const slots =
    report?.plan.task_type === task
      ? report.plan.samples
          .filter(
            (s) =>
              s.document_id === source.document_id &&
              s.version_id === source.version_id,
          )
          .flatMap((s) =>
            Array.from(
              { length: report.plan.attempts_per_sample },
              (_, attempt) => ({
                sample_id: s.id,
                attempt,
                split: s.split,
              }),
            ),
          )
          .filter(
            (s) =>
              ![...report.outcomes, ...report.generation_bindings].some(
                (used) =>
                  used.sample_id === s.sample_id && used.attempt === s.attempt,
              ),
          )
      : [];
  const selected = slots.find((s) => `${s.sample_id}:${s.attempt}` === slot);
  return (
    <fieldset disabled={disabled}>
      <legend>关联预先登记的评估（可选）</legend>
      <p>
        只关联当前这一步。模型和授权采用评估计划的固定配置；派发后不能换稿重抽。
      </p>
      {error && <PlainError error={error} />}
      <label>
        生成所属评估
        <select
          value={study}
          onChange={(e) => {
            setStudy(e.target.value);
            setReport(undefined);
            setSlot("");
            setError("");
            onChange();
          }}
        >
          <option value="">不关联评估</option>
          {studies.map((s) => (
            <option key={s.id} value={s.id}>
              {s.title}
            </option>
          ))}
        </select>
      </label>
      {report && (
        <>
          <p>
            固定模型：{report.plan.model} · 固定任务：{report.plan.task_type}
          </p>
          <label>
            预定生成尝试
            <select
              value={slot}
              onChange={(e) => {
                setSlot(e.target.value);
                onChange();
              }}
            >
              <option value="">请选择匹配的原稿与步骤</option>
              {slots.map((s) => (
                <option
                  key={`${s.sample_id}:${s.attempt}`}
                  value={`${s.sample_id}:${s.attempt}`}
                >
                  {s.split === "holdout" ? "留出" : "开发"}样本 · 第{" "}
                  {s.attempt + 1} 次
                </option>
              ))}
            </select>
          </label>
          {!slots.length && (
            <p>
              当前原稿和步骤没有未使用的预定尝试。请核对版本、任务类型，或先完成诊断进入修订。
            </p>
          )}
          <button
            disabled={!selected}
            onClick={() => {
              if (selected)
                onChange(
                  {
                    study_id: study,
                    sample_id: selected.sample_id,
                    attempt: selected.attempt,
                  },
                  report.plan.experiment_id,
                  report.plan.model,
                );
            }}
          >
            采用评估固定配置
          </button>
        </>
      )}
      {value && (
        <p role="status">本次生成将先登记到评估，再派发模型。尚未开始调用。</p>
      )}
    </fieldset>
  );
}
