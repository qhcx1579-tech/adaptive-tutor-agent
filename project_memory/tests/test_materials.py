import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from project_memory.learning import LearningStore
from project_memory.materials import MaterialsStore
from project_memory.portable import export_project
from project_memory.store import ProgressStore


class MaterialsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        (self.root / "course.json").write_text(json.dumps({"knowledge_file": "knowledge.json"}), encoding="utf-8")
        points = [
            {"id": "topic_basics", "name": "基础概念", "reference": "01"},
            {"id": "topic_core", "name": "核心方法", "reference": "12、13、14"},
        ]
        (self.root / "knowledge.json").write_text(json.dumps(points), encoding="utf-8")
        self.store = ProgressStore(self.root)
        self.learning = LearningStore(self.store)
        self.learning.initialize()
        self.materials = MaterialsStore(self.store)
        self.base = self.root / '学习资料'
        self.pic = self.base / '题目' / '基础' / '01.jpg'
        self.pic.parent.mkdir(parents=True)
        self.pic.write_bytes(b'picture')
        self.materials.book.write_text('### 01　题目\n[原图](题目/基础/01.jpg)\n', encoding='utf-8')
        self.materials.plan.write_text('复习01\n', encoding='utf-8')

    def review(self, path, status='Ready'):
        row = next(r for r in self.materials.inspect()['files'] if r['path'] == self.materials.relative(path))
        return self.materials.record(row['path'], row['sha256'], status, '测试：已核对题面')

    def test_link_is_not_review_and_change_invalidates(self):
        self.assertEqual(self.materials.inspect()['counts']['Pending'], 1)
        self.assertEqual(self.review(self.pic)['status'], 'saved')
        self.assertEqual(self.materials.inspect()['status'], 'ready')
        self.pic.write_bytes(b'changed')
        self.assertTrue(self.materials.inspect()['pending'][0]['changed'])
        self.assertEqual(self.materials.inspect()['status'], 'needs_attention')

    def test_duplicates_and_missing(self):
        self.review(self.pic)
        duplicate = self.pic.with_name('copy.jpg')
        duplicate.write_bytes(self.pic.read_bytes())
        self.assertEqual(len(self.materials.inspect()['duplicates']), 1)
        duplicate.unlink()
        self.pic.unlink()
        kinds = {i['kind'] for i in self.materials.inspect()['issues']}
        self.assertIn('broken_link', kinds)
        self.assertIn('missing_registered_file', kinds)

    def test_note_requires_plan_and_question_mapping(self):
        notes = self.base / '课堂笔记'
        notes.mkdir()
        note = notes / '原始 录音.md'
        note.write_text('课堂记录', encoding='utf-8')
        self.assertEqual(self.review(note)['status'], 'not_ready')
        index = notes / '索引.md'
        index.write_text('[原稿](原始 录音.md)\n[题册](../题册.md#01)', encoding='utf-8')
        self.materials.plan.write_text('复习01\n[索引](课堂笔记/索引.md)', encoding='utf-8')
        self.assertEqual(self.review(note)['status'], 'saved')
        self.assertEqual(self.review(index)['status'], 'saved')

    def test_question_without_knowledge_or_plan(self):
        with self.materials.book.open('a', encoding='utf-8') as stream:
            stream.write('### 99　新题\n')
        kinds = {i['kind'] for i in self.materials.inspect()['issues']}
        self.assertIn('question_without_plan', kinds)
        self.assertIn('question_without_knowledge', kinds)

    def test_readable_prefers_linked_classroom_markdown(self):
        note = self.base / '课堂笔记' / '课堂解法.md'
        note.parent.mkdir()
        note.write_text('[题册](../题册.md#01)', encoding='utf-8')
        self.materials.plan.write_text('复习01\n[课堂解法](课堂笔记/课堂解法.md)', encoding='utf-8')
        self.assertEqual(self.review(self.pic)['status'], 'saved')
        expected = self.materials.relative(note)
        self.assertEqual(self.materials.inspect()['question_coverage'][0]['readable'], expected)
        self.assertEqual(self.materials.recovery_summary()['untaught_classroom_questions'][0]['readable'],
                         expected)

    def test_core_readable_falls_back_to_anchored_book(self):
        labels = {'12': '区分两个类别', '13': '识别类别特征', '14': '说明判断依据'}
        folder = self.base / '题目' / '分类练习'
        folder.mkdir()
        with self.materials.book.open('a', encoding='utf-8') as book:
            for qid, title in labels.items():
                (folder / f'{qid}.jpg').write_bytes(qid.encode())
                book.write(f'### {qid}　{title}\n[题面](题目/分类练习/{qid}.jpg)\n')
        self.materials.plan.write_text('复习01、12、13、14', encoding='utf-8')
        for qid in labels:
            self.assertEqual(self.review(folder / f'{qid}.jpg')['status'], 'saved')
        book_path = self.materials.relative(self.materials.book)
        questions = self.materials.recovery_summary(focus_knowledge_ids=['topic_core'])['untaught_classroom_questions']
        for question, (qid, title) in zip(questions[:3], labels.items(), strict=True):
            self.assertEqual(question['question_id'], qid)
            self.assertEqual(question['notes'], [])
            self.assertEqual(question['readable'], f'{book_path}#{qid}-{title}')

    def test_handouts_are_scanned_reviewed_and_recorded(self):
        folder = self.base / '讲义'
        folder.mkdir()
        pdf = folder / '专项.pdf'
        pdf.write_bytes(b'%PDF-1.7\n')
        html = folder / 'print.html'
        html.write_text('<p>专项讲义</p>', encoding='utf-8')
        note = folder / '专项.md'
        note.write_text('[PDF](专项.pdf) [打印](print.html)', encoding='utf-8')
        handouts = self.materials.recovery_summary()['handouts']
        self.assertEqual({row['path'] for row in handouts},
                         {self.materials.relative(path) for path in (pdf, html, note)})
        for row in handouts:
            self.assertEqual(row['readable'], self.materials.relative(note))
            self.assertEqual(row['status'], 'Pending')
            self.assertTrue(row['indexed'])
            self.assertEqual(self.review(self.root / row['path'])['status'], 'saved')
        pdf_path = self.materials.relative(pdf)
        self.assertEqual(self.materials.record_usage('handout-1', pdf_path, 'taught', '已讲解')['status'],
                         'saved')
        self.assertEqual(self.materials.usage_history(material_path=pdf_path)[0]['stage'], 'taught')
        self.assertTrue(all(row['status'] == 'Ready' for row in self.materials.recovery_summary()['handouts']))

    def test_receipt_does_not_update_bkt(self):
        before = self.learning.profile()
        self.review(self.pic)
        self.assertEqual(before, self.learning.profile())

    def test_invalid_markdown_does_not_hide_other_materials(self):
        notes = self.base / '课堂笔记'
        notes.mkdir()
        (notes / 'broken.md').write_bytes(b'\xff')
        result = self.materials.inspect()
        self.assertEqual(len(result['files']), 2)
        self.assertIn('unreadable_document', {i['kind'] for i in result['issues']})

    def test_stale_receipt(self):
        row = self.materials.inspect()['files'][0]
        self.pic.write_bytes(b'new revision')
        result = self.materials.record(row['path'], row['sha256'], 'Ready', '旧版核对')
        self.assertEqual(result['status'], 'revision_conflict')

    def test_receipts_transfer_with_project(self):
        self.review(self.pic)
        for name in ('project_memory', 'skills'):
            (self.root / name).mkdir()
        for name in ('AGENTS.md', '文件说明.md', 'setup.ps1'):
            (self.root / name).write_text('test', encoding='utf-8')
        with TemporaryDirectory() as target:
            destination = Path(target) / 'copy'
            export_project(self.store, destination)
            copied = MaterialsStore(ProgressStore(destination))
            self.assertEqual(copied.inspect()['status'], 'ready')
            self.assertEqual(copied.inspect()['counts']['Ready'], 1)
