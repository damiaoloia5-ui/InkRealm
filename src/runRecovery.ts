import type { StreamEvent } from "./api";

type Send = (onEvent: (event: StreamEvent) => void) => Promise<void>;

// Never retry a generation here: a disconnected stream may already be charged.
export async function runWithRecovery(
  send: Send,
  onEvent: (event: StreamEvent) => void,
  recover: (id: string) => Promise<void>,
) {
  let id = "";
  let failure: unknown;
  try {
    await send(event => {
      if (event.skill_call_id) id = event.skill_call_id;
      onEvent(event);
    });
  } catch (error) { failure = error; }
  if (id) {
    try { await recover(id); }
    catch (error) {
      if (failure) throw new AggregateError([failure, error], "生成已中断，暂未读到保存结果。请用运行编号找回，勿重复生成。", { cause: error });
      throw error;
    }
  }
  if (failure) throw failure;
}
