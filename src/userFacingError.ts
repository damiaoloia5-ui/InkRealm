export function errorAdvice(message: string): string {
  if (/已保存的工具资料/.test(message))
    return "这份工具资料暂时无法打开。请保留备份并联系支持，其他创作工具仍可使用。";
  if (
    /未连接|先连接|Failed to fetch|NetworkError|fetch failed|ECONNREFUSED/i.test(
      message,
    )
  )
    return "暂时连接不上写作服务。请稍后重试；如果仍不成功，重新打开墨境。需要 AI 的操作还请检查首页的 AI 设置。";
  if (/过期|已变化|不一致|stale|conflict|409|依据.*变化/i.test(message))
    return "这份资料在操作期间发生了变化。请保留当前输入，重新读取或检查最新资料后再试，避免覆盖已有内容。";
  if (/预算|上限|额度|余额|429|budget|quota/i.test(message))
    return "这次操作超过了允许的使用量。请减少处理的章节或生成次数，或检查 AI 设置中的使用上限和账户余额。";
  if (/授权|权限|401|403|permission|unauthorized/i.test(message))
    return "这次操作尚未获得所需许可。请检查页面上的确认选项；使用 AI 时，还需检查账户连接和资料发送许可。";
  if (
    /必填|不能为空|请填写|请选择|无效|格式|validation|422|invalid/i.test(
      message,
    )
  )
    return "有内容还没填好。请检查必填项、所选文件或输入范围，修改后再试。";
  return "这次操作没有完成。请查看下方具体原因，保留当前内容后再试；仍无法处理时，可复制详情用于排查。";
}
