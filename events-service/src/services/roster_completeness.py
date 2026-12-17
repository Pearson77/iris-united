"""Conservative automatic OCR coverage; missing draft/source rows require review."""
from collections import Counter
from src.services.student_selection import selection_payload
from src.services.memo_participants import contribution

def norm(value):return ' '.join(str(value or '').casefold().replace('ё','е').split())
def omissions(event,document,rows,covered):
    # Draft and previous scan may describe the same people, so compare each
    # independently rather than summing them and falsely requiring duplicates.
    source=Counter(norm((e.get('snapshot')or{}).get('full_name'))for e in contribution(document)if (e.get('snapshot')or{}).get('full_name'))
    planned=Counter(norm(r.get('full_name'))for r in selection_payload(event)['rows']if r.get('memo_subdivision_id')in covered)
    actual=Counter(norm(r.get('source_name')or r.get('full_name'))for r in rows)
    return (planned-actual)or(source-actual)
