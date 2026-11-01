import { errorAdvice } from "./userFacingError";
import "./workflow-guide.css";

export default function PlainError({ error }: { error: string }) {
  const detail = error.replace(/^Error:\s*/, "");
  const readable =
    /[\u4e00-\u9fff]/.test(detail) &&
    detail.length < 220 &&
    !/[{}]|Traceback|at \w+\(/.test(detail);
  return (
    <div className="plain-error" role="alert">
      <p>{errorAdvice(detail)}</p>
      {readable && <p>{detail}</p>}
      <details>
        <summary>查看具体原因（排查问题时使用）</summary>
        <pre style={{ whiteSpace: "pre-wrap" }}>{detail}</pre>
      </details>
    </div>
  );
}
