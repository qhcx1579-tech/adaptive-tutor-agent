"""Track classroom source revisions and actual teaching usage independently of mastery."""

import hashlib
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from urllib.parse import unquote

from .course_config import load_course_config
from .store import _text


USAGE_STAGES = ("cited_in_lesson", "taught", "independent_practiced")
STAGE_RANK = {"prepared": 0, "cited_in_lesson": 1, "taught": 2, "independent_practiced": 3}


def initialize_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS material_receipts (
        path TEXT NOT NULL, sha256 TEXT NOT NULL, status TEXT NOT NULL
        CHECK(status IN ('Reviewed','NeedsReview','Ready')),
        evidence TEXT NOT NULL, recorded_at TEXT NOT NULL,
        PRIMARY KEY(path,sha256))""")
    db.execute("""CREATE TABLE IF NOT EXISTS material_usage (
        usage_id TEXT PRIMARY KEY,
        session_id TEXT REFERENCES teaching_sessions(id),
        question_id TEXT,
        material_path TEXT NOT NULL,
        stage TEXT NOT NULL CHECK(stage IN ('cited_in_lesson','taught','independent_practiced')),
        evidence TEXT NOT NULL,
        recorded_at TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS usage_by_question ON material_usage(question_id, recorded_at)")
    db.execute("CREATE INDEX IF NOT EXISTS usage_by_path ON material_usage(material_path, recorded_at)")


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def text_links(text, parent):
    result = []
    for target in re.findall(r'\]\(([^)]+)\)', text):
        target = unquote(target.strip().strip('<>'))
        target, _, anchor = target.partition('#')
        if target and not re.match(r'^[a-zA-Z][\w+.-]*:', target):
            result.append(((parent / target).resolve(), anchor))
    return result


class MaterialsStore:
    def __init__(self, store):
        self.store = store
        self.root = store.project_root
        self.config = load_course_config(self.root)
        self.base = self.config.resolve_optional(self.root, self.config.materials_dir)
        if self.base is None:
            raise ValueError("materials_dir 必须指定项目内的资料目录")
        self.book = self.config.resolve_optional(self.root, self.config.book_file)
        self.plan = self.config.resolve_optional(self.root, self.config.plan_file)

    def relative(self, path):
        return path.relative_to(self.root).as_posix()

    def inventory(self):
        files = []
        for name in ('题目', '课堂笔记', '课件', '讲义'):
            directory = self.base / name
            if directory.is_dir():
                for path in sorted(directory.rglob('*')):
                    if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(directory.resolve()):
                        files.append(path)
        return files

    def _read_usage(self, db):
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'material_usage' not in tables:
            return []
        db.row_factory = sqlite3.Row
        return [dict(r) for r in db.execute(
            "SELECT usage_id,session_id,question_id,material_path,stage,evidence,recorded_at "
            "FROM material_usage ORDER BY recorded_at DESC, rowid DESC"
        ).fetchall()]

    def inspect(self):
        """Read-only audit; a changed hash can never inherit an earlier receipt."""
        files = self.inventory()
        issues = []

        def read(path):
            if path is None or not path.is_file():
                return ''
            try:
                return path.read_text(encoding='utf-8-sig')
            except (UnicodeError, OSError) as exc:
                issues.append({'kind': 'unreadable_document', 'path': self.relative(path), 'detail': str(exc)})
                return ''

        book_text = read(self.book)
        plan_text = read(self.plan)
        sections = re.split(r'(?m)^###\s+(\d+\s+[^\n]*)\n', book_text)
        headings = sections[1::2]
        question_ids = [heading.split(maxsplit=1)[0] for heading in headings]
        book_locations = {}
        for qid, heading in zip(question_ids, headings):
            slug = re.sub(r'[^\w\s-]', '', heading.strip().lower())
            book_locations[qid] = f"{self.relative(self.book)}#{re.sub(r'\s+', '-', slug)}"
        for required in (self.book, self.plan):
            if required is not None and not required.is_file():
                issues.append({'kind': 'missing_index', 'path': self.relative(required)})
        for qid in sorted(set(question_ids)):
            if question_ids.count(qid) > 1:
                issues.append({'kind': 'duplicate_question', 'question': qid})
        note_files = [p for p in files if p.suffix.lower() == '.md' and ('课堂笔记' in p.parts or '课件' in p.parts)]
        handouts = {p for p in files if p.is_relative_to(self.base / '讲义')}
        handout_notes = sorted(p for p in handouts if p.suffix.lower() == '.md')
        documents = {p: read(p) for p in note_files}
        documents.update((p, read(p)) for p in handout_notes)
        if self.book is not None:
            documents[self.book] = book_text
        if self.plan is not None:
            documents[self.plan] = plan_text
        graph = {p: [target for target, _ in text_links(body, p.parent)] for p, body in documents.items()}
        for source, targets in graph.items():
            for target in targets:
                if not target.is_relative_to(self.root) or not target.is_file():
                    issues.append({'kind': 'broken_link', 'source': self.relative(source), 'target': str(target)})

        mapped_notes = set()
        notes_by_question: dict[str, set[str]] = {}
        for note in note_files:
            if self.book is None:
                mapped_notes.add(note)
                continue
            for target, anchor in text_links(documents[note], note.parent):
                match = re.match(r'^(\d+)(?:-|$)', anchor)
                if target == self.book and match:
                    if match[1] in question_ids:
                        mapped_notes.add(note)
                        notes_by_question.setdefault(match[1], set()).add(self.relative(note))
                        for linked in graph.get(note, []):
                            if linked in note_files:
                                notes_by_question[match[1]].add(self.relative(linked))
                    else:
                        issues.append({'kind': 'broken_question_anchor', 'source': self.relative(note), 'question': match[1]})
        mapped_notes |= {t for p in mapped_notes for t in graph.get(p, []) if t in note_files}

        reachable = {p for p in (self.plan, self.book) if p is not None}
        while True:
            expanded = reachable | {t for p in reachable for t in graph.get(p, []) if t.is_relative_to(self.root)}
            if expanded == reachable:
                break
            reachable = expanded

        # A readable handout can explicitly link its original editions without entering a fixed exam pool.
        handout_readable = {}
        for note in handout_notes:
            sources = [p for p in graph[note] if p in handouts and p.suffix.lower() != '.md']
            if sources:
                handout_readable[note] = self.relative(note)
                for source in sources:
                    handout_readable.setdefault(source, self.relative(note))

        receipts, references, usages = {}, {}, []
        if self.store.database.exists():
            with closing(sqlite3.connect(self.store.database.as_uri() + '?mode=ro', uri=True)) as db:
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if 'material_receipts' in tables:
                    receipts = {(p, h): (s, e, d) for p, h, s, e, d in db.execute('SELECT * FROM material_receipts')}
                if 'knowledge_points' in tables:
                    references = {k: set(re.findall(r'(?<!\d)\d{2,}(?!\d)', ref))
                                  for k, ref in db.execute('SELECT id,reference FROM knowledge_points')}
                usages = self._read_usage(db)

        plan_without_dates = re.sub(r'\d{4}-\d{2}-\d{2}', '', plan_text)
        planned = set(re.findall(r'(?<!\d)\d{2,}(?!\d)', plan_without_dates)) if self.plan else set()
        question_sources = set()
        images_by_question: dict[str, list[str]] = {}
        for qid, body in zip(question_ids, sections[2::2]):
            sources = [target for target, _ in text_links(body, self.book.parent) if target in files]
            if not sources:
                issues.append({'kind': 'question_without_source', 'question': qid})
            question_sources.update(sources)
            images_by_question[qid] = [self.relative(s) for s in sources]
        for qid in question_ids:
            if not any(qid in refs for refs in references.values()):
                issues.append({'kind': 'question_without_knowledge', 'question': qid})
            if self.plan is not None and qid not in planned:
                issues.append({'kind': 'question_without_plan', 'question': qid})

        readable_by_question = {}
        source_questions = {}
        for qid in question_ids:
            notes = sorted(notes_by_question.get(qid, ()))
            readable_by_question[qid] = notes[0] if notes else book_locations[qid]
            for source in images_by_question[qid]:
                source_questions.setdefault(source, set()).add(qid)

        rows = []
        status_by_path = {}
        for path in files:
            rel = self.relative(path)
            qids = source_questions.get(rel, set())
            readable = handout_readable.get(path)
            if readable is None:
                if path.suffix.lower() in ('.md', '.html', '.htm'):
                    readable = rel
                elif len(qids) == 1:
                    readable = readable_by_question[next(iter(qids))]
                elif qids:
                    readable = self.relative(self.book)
            try:
                sha = digest(path)
            except OSError as exc:
                issues.append({'kind': 'unreadable_file', 'path': rel, 'detail': str(exc)})
                rows.append({'path': rel, 'sha256': None, 'status': 'NeedsReview', 'indexed': False,
                             'changed': False, 'evidence': None, 'readable': readable})
                status_by_path[rel] = 'NeedsReview'
                continue
            receipt = receipts.get((rel, sha))
            if path in handouts:
                indexed = path in reachable or path in handout_readable
            elif '题目' in path.parts:
                indexed = path in question_sources
            elif self.plan is None:
                indexed = True
            else:
                indexed = path in reachable and path in mapped_notes
            if '待整理' in path.parts or path.parent == self.base / '题目':
                indexed = False
            status = receipt[0] if receipt else 'Pending'
            if status == 'Ready' and not indexed:
                status = 'NeedsReview'
            elif status == 'Reviewed' and indexed:
                status = 'Indexed'
            status_by_path[rel] = status
            rows.append({'path': rel, 'sha256': sha, 'status': status, 'indexed': indexed,
                         'changed': not receipt and any(p == rel for p, h in receipts),
                         'evidence': receipt[1] if receipt else None, 'readable': readable})

        present = {row['path'] for row in rows}
        current_hashes = {row['sha256'] for row in rows}
        for path in sorted({p for p, h in receipts} - present):
            if not any(p == path and h in current_hashes for p, h in receipts):
                issues.append({'kind': 'missing_registered_file', 'path': path})
        by_hash = {}
        for row in rows:
            if row['sha256'] is not None:
                by_hash.setdefault(row['sha256'], []).append(row['path'])
        duplicates = [v for v in by_hash.values() if len(v) > 1]
        pending = [row for row in rows if row['status'] != 'Ready']

        # Build per-question coverage from material_usage so prepared vs taught vs independent is explicit.
        stage_by_q: dict[str, str] = {}
        usages_by_q: dict[str, list[dict]] = {}
        for u in usages:
            qid = u.get('question_id')
            if qid:
                usages_by_q.setdefault(qid, []).append(u)
                prev = stage_by_q.get(qid, 'prepared')
                if STAGE_RANK[u['stage']] > STAGE_RANK[prev]:
                    stage_by_q[qid] = u['stage']
                continue
            # Without explicit question_id, only auto-attribute exclusive 1-to-1 images
            # (never fan out shared classroom notes or multi-question composite pages).
            mpath = u.get('material_path')
            matched_qids = [cand_qid for cand_qid, imgs in images_by_question.items() if mpath in imgs]
            if len(matched_qids) == 1:
                only_qid = matched_qids[0]
                usages_by_q.setdefault(only_qid, []).append(u)
                prev = stage_by_q.get(only_qid, 'prepared')
                if STAGE_RANK[u['stage']] > STAGE_RANK[prev]:
                    stage_by_q[only_qid] = u['stage']

        question_coverage = []
        for qid in question_ids:
            imgs = images_by_question.get(qid, [])
            notes = sorted(notes_by_question.get(qid, ()))
            ready = bool(imgs) and all(status_by_path.get(p) == 'Ready' for p in imgs)
            raw_stage = stage_by_q.get(qid, 'prepared')
            bucket = 'independent_practiced' if raw_stage == 'independent_practiced' else (
                'taught' if raw_stage in ('cited_in_lesson', 'taught') else 'prepared'
            )
            k_ids = [k for k, refs in references.items() if qid in refs]
            question_coverage.append({
                'question_id': qid,
                'knowledge_ids': k_ids,
                'ready': ready,
                'stage': bucket,
                'images': imgs,
                'notes': notes,
                'readable': readable_by_question[qid],
                'usage_count': len(usages_by_q.get(qid, [])),
            })

        coverage_counts = {
            s: sum(1 for item in question_coverage if item['stage'] == s)
            for s in ('prepared', 'taught', 'independent_practiced')
        }
        untaught = [item for item in question_coverage if item['ready'] and item['stage'] == 'prepared']

        return {
            'status': 'ready' if not pending and not issues and not duplicates else 'needs_attention',
            'counts': {s: sum(r['status'] == s for r in rows) for s in ('Pending', 'Reviewed', 'Indexed', 'Ready', 'NeedsReview')},
            'files': rows,
            'handouts': [row for row in rows if (self.root / row['path']) in handouts],
            'pending': pending,
            'issues': issues,
            'duplicates': duplicates,
            'question_count': len(question_ids),
            'coverage_counts': coverage_counts,
            'question_coverage': question_coverage,
            'untaught_classroom_questions': untaught,
            'recent_usages': usages[:10],
        }

    def recovery_summary(self, max_untaught: int = 10, focus_knowledge_ids: list[str] | None = None):
        """Compact, high-signal view for recover_learning_context, prioritizing focus topics & recent classroom notes."""
        audit = self.inspect()
        focus = set(focus_knowledge_ids or ())

        def sort_key(item):
            in_focus = 0 if (focus and any(k in focus for k in item['knowledge_ids'])) else 1
            has_notes = 0 if item['notes'] else 1
            latest_note = max(item['notes']) if item['notes'] else ''
            qid_num = int(item['question_id']) if item['question_id'].isdigit() else 999999
            # Prefer focus topics, then questions linked to recent classroom notes, then ascending question_id
            return (in_focus, has_notes, '' if not latest_note else ''.join(chr(0x10FFFF - ord(c)) for c in latest_note[:24]), qid_num)

        prioritized = sorted(audit['untaught_classroom_questions'], key=sort_key)
        return {
            'status': audit['status'],
            'counts': audit['counts'],
            'pending': audit['pending'],
            'handouts': audit['handouts'],
            'issues': audit['issues'],
            'duplicates': audit['duplicates'],
            'question_count': audit['question_count'],
            'coverage_counts': audit['coverage_counts'],
            'untaught_total': len(prioritized),
            'untaught_classroom_questions': prioritized[:max_untaught],
            'recent_usages': audit['recent_usages'][:5],
        }

    def record(self, path, sha256, status, evidence):
        """Accept explicit human/AI review evidence, never infer reading from existence."""
        if status not in ('Reviewed', 'NeedsReview', 'Ready'):
            raise ValueError('无效资料状态')
        evidence = _text(evidence, '内容核对依据', 3000)
        audit = self.inspect()
        row = next((r for r in audit['files'] if r['path'] == path), None)
        if row is None or row['sha256'] is None or row['sha256'] != sha256:
            return {'status': 'revision_conflict', 'path': path}
        if status == 'Ready' and (not row['indexed'] or any(i['kind'] != 'missing_registered_file' for i in audit['issues']) or any(path in group for group in audit['duplicates'])):
            return {'status': 'not_ready', 'path': path, 'issues': audit['issues']}
        with closing(sqlite3.connect(self.store.database)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            initialize_schema(db)
            if digest(self.root / path) != sha256:
                return {'status': 'revision_conflict', 'path': path}
            db.execute('''INSERT INTO material_receipts VALUES (?,?,?,?,?)
                ON CONFLICT(path,sha256) DO UPDATE SET status=excluded.status,
                evidence=excluded.evidence,recorded_at=excluded.recorded_at''',
                (path, sha256, status, evidence, datetime.now(timezone.utc).isoformat()))
        return {'status': 'saved', 'path': path, 'material_status': status}

    def record_usage(self, usage_id: str, material_path: str, stage: str, evidence: str,
                     session_id: str | None = None, question_id: str | None = None):
        """Record verifiable teaching usage of an ingested material (prepared -> taught -> independent)."""
        usage_id = _text(usage_id, '使用记录标识', 120)
        material_path = _text(material_path, '资料路径', 400).replace('\\', '/')
        if stage not in USAGE_STAGES:
            raise ValueError('无效授课使用阶段')
        evidence = _text(evidence, '授课引用说明', 1200)
        if session_id is not None:
            session_id = _text(session_id, '教学活动标识', 120)
        if question_id is not None:
            question_id = _text(str(question_id), '题号', 40)
        target = (self.root / material_path).resolve()
        if not target.is_relative_to(self.root.resolve()) or not target.is_file():
            raise ValueError(f'资料文件不存在：{material_path}')
        material_path = self.relative(target)
        values = (usage_id, session_id, question_id, material_path, stage, evidence)
        with closing(sqlite3.connect(self.store.database)) as db, db:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('BEGIN IMMEDIATE')
            initialize_schema(db)
            prior = db.execute(
                'SELECT usage_id,session_id,question_id,material_path,stage,evidence FROM material_usage WHERE usage_id=?',
                (usage_id,),
            ).fetchone()
            if prior:
                if tuple(prior) != values:
                    raise ValueError(f'使用记录标识内容冲突：{usage_id}')
                return {'status': 'already_saved', 'usage_id': usage_id}
            if session_id is not None and not db.execute(
                'SELECT 1 FROM teaching_sessions WHERE id=?', (session_id,)
            ).fetchone():
                raise ValueError(f'未知教学活动：{session_id}')
            recorded_at = datetime.now(timezone.utc).isoformat(timespec='seconds')
            db.execute(
                'INSERT INTO material_usage VALUES (?,?,?,?,?,?,?)',
                (*values, recorded_at),
            )
        return {'status': 'saved', 'usage_id': usage_id, 'stage': stage, 'recorded_at': recorded_at}

    def usage_history(self, question_id: str | None = None, material_path: str | None = None, limit: int = 30):
        if not self.store.database.exists():
            return []
        with closing(sqlite3.connect(self.store.database.as_uri() + '?mode=ro', uri=True)) as db:
            usages = self._read_usage(db)
        if question_id is not None:
            usages = [u for u in usages if u.get('question_id') == str(question_id)]
        if material_path is not None:
            norm = material_path.replace('\\', '/')
            usages = [u for u in usages if u.get('material_path') == norm]
        return usages[:limit]
