"""Immutable provenance for generated manuscript candidates."""
SCENE_CANDIDATE_DDL = [
    '''CREATE TABLE scene_candidates (
       project_id TEXT NOT NULL, chapter_id TEXT NOT NULL, version_id TEXT NOT NULL,
       branch_id TEXT NOT NULL, call_id TEXT NOT NULL, root_call_id TEXT NOT NULL,
       content_hash TEXT NOT NULL, provenance_hash TEXT NOT NULL, payload TEXT NOT NULL,
       PRIMARY KEY(project_id,chapter_id,version_id), UNIQUE(project_id,call_id),
       FOREIGN KEY(project_id,chapter_id,version_id) REFERENCES versions(project_id,chapter_id,id))''',
    '''CREATE TRIGGER scene_candidates_no_update BEFORE UPDATE ON scene_candidates
       BEGIN SELECT RAISE(ABORT,'scene provenance is immutable'); END''',
    '''CREATE TRIGGER scene_candidates_no_delete BEFORE DELETE ON scene_candidates
       BEGIN SELECT RAISE(ABORT,'scene provenance is retained'); END''',
]
