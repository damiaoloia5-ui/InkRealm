import { api } from "./api";
import type { Project } from "./planning";

export type Chapter = {
  id: string;
  document_id: string;
  title: string;
  position: number;
};
export type Version = {
  id: string;
  content_hash: string;
  created_by: string;
  status: string;
};
export type DraftSession = {
  id: string;
  writer_session_id: string;
  base_accepted_revision: number;
  ack_seq: number;
  content_hash: string | null;
  recoverable: boolean;
  base_conflict: boolean;
};
export type Preference = {
  id: string;
  fingerprint: string;
  status: string;
  payload: { rule_text: string; scope: Record<string, unknown> };
};
export type StudioState = {
  project: Project;
  chapters: Chapter[];
  readiness: {
    epoch: number;
    status: string;
    memory_ready: boolean;
    manuscript_revision: number;
    memory_revision: number;
  };
  memory: { base_revision: number; memory_revision: number };
  jobs: { epoch: number; checkpoint_seq: number; status: string }[];
  preferences: { revision: number; preferences: Preference[] };
  documents: { id: string; title: string; document_kind: string }[];
};
export type ChapterState = {
  versions: Version[];
  drafts: DraftSession[];
  acceptance: {
    base_revision: number;
    current_version: string | null;
    events: {
      id?: string;
      request_id: string;
      operation: string;
      revision: number;
    }[];
  };
  provenance: {
    version_id: string;
    call_id: string;
    payload: { unresolved: string[] };
  }[];
};
export const uid = () => crypto.randomUUID().replaceAll("-", "");
export const studioBase = (project: Project) =>
  `/workspace/studio/projects/${project.id}`;
export const command = <T>(path: string, arguments_: unknown) =>
  api<T>(path, "POST", { arguments: arguments_ });
export async function hash(text: string) {
  return Array.from(
    new Uint8Array(
      await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text)),
    ),
  )
    .map((n) => n.toString(16).padStart(2, "0"))
    .join("");
}
export const defaultBudget = {
  window_tokens: 64000,
  input_tokens: 50000,
  output_tokens: 10000,
  overhead_tokens: 2000,
  safety_tokens: 2000,
};
