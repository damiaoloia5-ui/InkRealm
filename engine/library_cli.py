"""Explicit-directory M1 storage entrypoint: python -m engine.library_cli."""
import argparse
import json
from pathlib import Path
import sqlite3

from engine.library import Library, LibraryError


def main():
    parser = argparse.ArgumentParser(description='墨境 M1 版本库（不会迁移 M0 草稿）')
    parser.add_argument('--directory', required=True, type=Path)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('projects')
    commands.add_parser('audit')
    create = commands.add_parser('create-project')
    create.add_argument('title')
    chapters = commands.add_parser('chapters')
    chapters.add_argument('project')
    chapter = commands.add_parser('create-chapter')
    chapter.add_argument('project')
    chapter.add_argument('title')
    versions = commands.add_parser('versions')
    versions.add_argument('project')
    versions.add_argument('chapter')
    ingest = commands.add_parser('import')
    ingest.add_argument('project')
    ingest.add_argument('chapter')
    ingest.add_argument('file', type=Path)
    ingest.add_argument('--parent')
    export = commands.add_parser('export')
    export.add_argument('project')
    export.add_argument('chapter')
    export.add_argument('version')
    export.add_argument('file', type=Path)
    args = parser.parse_args()
    try:
        library = Library(args.directory)
        if args.command == 'projects':
            result = library.list_projects()
        elif args.command == 'audit':
            result = library.audit()
        elif args.command == 'create-project':
            result = {'project_id': library.create_project(args.title)}
        elif args.command == 'chapters':
            result = library.list_chapters(args.project)
        elif args.command == 'create-chapter':
            result = {'chapter_id': library.create_chapter(args.project, args.title)}
        elif args.command == 'versions':
            result = library.list_versions(args.project, args.chapter)
        elif args.command == 'import':
            result = library.add_version(args.project, args.chapter, args.file.read_bytes(),
                                         parent_id=args.parent,
                                         status='candidate' if args.parent else 'original')
        else:
            data = library.read_version(args.project, args.chapter, args.version)
            with args.file.open('xb') as file:
                file.write(data)
            result = {'exported': str(args.file), 'bytes': len(data)}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2 if args.command == 'audit' and result['recovery_required'] else 0
    except (LibraryError, OSError, sqlite3.Error) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
