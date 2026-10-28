"""Additive schema v5: articles do not impersonate novel chapters."""

DOCUMENT_DDL = [
    '''CREATE TABLE text_documents (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
       document_kind TEXT NOT NULL CHECK(document_kind='article'), title TEXT NOT NULL,
       active_revision INTEGER NOT NULL DEFAULT 0 CHECK(active_revision>=0), UNIQUE(project_id,id))''',
    '''CREATE TABLE document_imports (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, document_id TEXT NOT NULL,
       original_hash TEXT NOT NULL, text_hash TEXT NOT NULL, metadata TEXT NOT NULL,
       fingerprint TEXT NOT NULL, created_at TEXT NOT NULL,
       UNIQUE(project_id,document_id), UNIQUE(project_id,document_id,id),
       FOREIGN KEY(project_id,document_id) REFERENCES text_documents(project_id,id))''',
    '''CREATE TABLE document_versions (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, document_id TEXT NOT NULL,
       content_hash TEXT NOT NULL, import_id TEXT NOT NULL, status TEXT NOT NULL CHECK(status='original'),
       UNIQUE(project_id,document_id,id),
       FOREIGN KEY(project_id,document_id,import_id) REFERENCES document_imports(project_id,document_id,id))''',
    '''CREATE TABLE refinement_jobs (id TEXT PRIMARY KEY, project_id TEXT NOT NULL,
       article_document_id TEXT, article_version_id TEXT, chapter_id TEXT, chapter_version_id TEXT,
       payload TEXT NOT NULL, fingerprint TEXT NOT NULL, status TEXT NOT NULL CHECK(status='created'),
       created_at TEXT NOT NULL,
       CHECK((article_document_id IS NOT NULL AND article_version_id IS NOT NULL AND chapter_id IS NULL AND chapter_version_id IS NULL)
          OR (article_document_id IS NULL AND article_version_id IS NULL AND chapter_id IS NOT NULL AND chapter_version_id IS NOT NULL)),
       FOREIGN KEY(project_id,article_document_id,article_version_id) REFERENCES document_versions(project_id,document_id,id),
       FOREIGN KEY(project_id,chapter_id,chapter_version_id) REFERENCES versions(project_id,chapter_id,id))''',
    '''CREATE TRIGGER text_document_identity_no_update BEFORE UPDATE OF id,project_id,document_kind ON text_documents
       BEGIN SELECT RAISE(ABORT,'document identity is immutable'); END''',
    '''CREATE TRIGGER text_document_no_delete BEFORE DELETE ON text_documents
       BEGIN SELECT RAISE(ABORT,'documents are retained'); END''',
]
for _table in ('document_imports', 'document_versions', 'refinement_jobs'):
    for _operation in ('UPDATE', 'DELETE'):
        DOCUMENT_DDL.append(f'''CREATE TRIGGER {_table}_no_{_operation.lower()} BEFORE {_operation} ON {_table}
            BEGIN SELECT RAISE(ABORT,'document history is immutable'); END''')

DOCUMENT_BLOB_QUERY = ('SELECT project_id,original_hash AS content_hash FROM document_imports UNION '
                       'SELECT project_id,text_hash AS content_hash FROM document_imports UNION '
                       'SELECT project_id,content_hash FROM document_versions')
