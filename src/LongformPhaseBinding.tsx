import { useEffect, useState } from "react";
import { api } from "./api";

export type PhaseBinding = {
  project_id: string;
  study_id: string;
  phase: string;
  case_id: string;
};
type Option = PhaseBinding & {
  title: string;
  model: string;
  configuration_frozen: boolean;
};
export const phaseNames: Record<string, string> = {
  initial_build: "首建记忆",
  rebuild: "改稿后重建",
  generation: "固定场景试写",
  continuous: "连续试写",
};
export default function LongformPhaseBinding({
  base,
  stage,
  disabled,
  onChange,
}: {
  base: string;
  stage: string;
  disabled: boolean;
  onChange: (value: PhaseBinding | undefined) => void;
}) {
  const [options, setOptions] = useState<Option[]>([]);
  const [selection, setSelection] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let closed = false;
    setSelection("");
    setOptions([]);
    void api<Option[]>(
      `${base}/longform-phase-options?stage=${encodeURIComponent(stage)}`,
    )
      .then((v) => {
        if (!closed) setOptions(v);
      })
      .catch((e) => {
        if (!closed) setError(String(e));
      });
    return () => {
      closed = true;
    };
  }, [base, stage]);
  const selected = options.find(
    (o) => `${o.study_id}:${o.phase}:${o.case_id}` === selection,
  );
  if (!options.length) return error ? <p role="alert">{error}</p> : null;
  return (
    <fieldset disabled={disabled}>
      <legend>归入长篇效果测试阶段（可选）</legend>
      <p>
        仅测试副本提供此入口。先在长篇效果测试页固定阶段配置；发送前关联，失败与中断也占用共享预算。
      </p>
      <label>
        本次调用所属阶段
        <select
          value={selection}
          onChange={(e) => {
            const value = e.target.value;
            setSelection(value);
            const item = options.find(
              (o) => `${o.study_id}:${o.phase}:${o.case_id}` === value,
            );
            onChange(
              item
                ? {
                    project_id: item.project_id,
                    study_id: item.study_id,
                    phase: item.phase,
                    case_id: item.case_id,
                  }
                : undefined,
            );
          }}
        >
          <option value="">普通创作，不归入测试</option>
          {options.map((o) => (
            <option
              key={`${o.study_id}:${o.phase}:${o.case_id}`}
              value={`${o.study_id}:${o.phase}:${o.case_id}`}
              disabled={!o.configuration_frozen}
            >
              {o.title} · {phaseNames[o.phase]} · {o.case_id.slice(0, 12)}
              {!o.configuration_frozen ? "（尚未固定配置）" : ""}
            </option>
          ))}
        </select>
      </label>
      {selected && (
        <p>
          固定模型：{selected.model}
          。更换测试阶段会建立新的调用编号，已有结果保留。
        </p>
      )}
    </fieldset>
  );
}
