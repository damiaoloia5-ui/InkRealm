export type Comparison = {
  selected_count: number;
  note: string;
  unlinked_ids: string[];
  groups: {
    document_id: string;
    version_id: string;
    provider: string;
    endpoint: string;
    provider_version: string;
    selected_reports_result: string;
    goals: {
      metric: string;
      goal_result: string;
      report_count: number;
      whole_report_count: number;
      segment_ids: string[];
      unknown_ids: string[];
      coverage: number;
      reason: string;
      values: { report_id: string; value: unknown; unit: string }[];
    }[];
  }[];
};

const verdicts: { [key: string]: string } = {
  met: "所选报告均满足目标",
  not_met: "存在未满足目标的报告",
  indeterminate: "证据不足，无法判断",
};

export default function DetectionComparisonView({
  value,
}: {
  value: Comparison;
}) {
  return (
    <section aria-label="报告比较结果" className="studio-review">
      <h3>所选报告比较</h3>
      <p>{value.note}</p>
      <p>
        选择了 {value.selected_count} 份记录；未关联 {value.unlinked_ids.length}{" "}
        份。
      </p>
      {value.groups.map((group, index) => (
        <div className="studio-review" key={index}>
          <h4>
            {group.provider} · {group.endpoint}
          </h4>
          <p>
            稿件版本：{group.version_id.slice(0, 8)} · 服务版本：
            {group.provider_version}
          </p>
          <strong>
            {verdicts[group.selected_reports_result] ??
              group.selected_reports_result}
          </strong>
          {group.goals.map((goal, i) => (
            <div key={i}>
              <p>
                {goal.metric === "ai" ? "AI" : "疑似"} 指标：
                {verdicts[goal.goal_result] ?? goal.goal_result}
              </p>
              <p>
                所选 {goal.report_count} 份 · 可判定全文{" "}
                {goal.whole_report_count} 份 · 片段 {goal.segment_ids.length} 份
                · 未确定 {goal.unknown_ids.length} 份
              </p>
              <p>已核对范围的覆盖并集：{(goal.coverage * 100).toFixed(1)}%</p>
              <p>{goal.reason}</p>
              <details>
                <summary>逐份查看原始指标</summary>
                {goal.values.map((entry) => (
                  <p key={entry.report_id}>
                    {entry.report_id.slice(0, 8)}：{JSON.stringify(entry.value)}
                    （{entry.unit}）
                  </p>
                ))}
              </details>
            </div>
          ))}
        </div>
      ))}
    </section>
  );
}
