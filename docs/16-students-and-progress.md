# Students, Rosters, and Progress Tracking

**Status: Milestone 7.5 local foundation implemented.** SQLite schema v2,
roster/CSV APIs, assignments, student QR sheets, identity review, grading revisions,
and progress calculations are deployed on the Pi. See [implementation and
verification](17-student-foundation.md) for current commands and evidence.
Supabase synchronization and the full local/online dashboard tools remain later
milestones. [Milestone 7 evidence](15-local-persistence.md) remains valid.

## 1. Agreed requirements and boundaries

| Area | Decision |
| --- | --- |
| Organization | Classes/teaching groups and subjects; a student can join multiple groups |
| Student identity | Required school/teacher student ID and full name; optional email; separate stable internal UUID |
| Dashboards | Same core roster, CSV import, identification, review, and progress tools locally and online |
| Imports | CSV only, with previewed additions/updates matched by school ID |
| Identification | Student QR printed on the exam sheet, with manual fallback |
| Unidentified scans | Save in an unassigned review queue; exclude from student summaries until linked |
| Attempts | Latest final attempt per logical exam; retain previous attempts |
| Overall average | Points weighted; closed/overdue missing assignments count as zero |
| Missing threshold | Due time has passed or teacher has closed the exam |
| Corrections | Teacher can correct scores/feedback with a reason; preserve original and revision history |
| Synchronization | Bidirectional roster changes; teacher resolves concurrent-edit conflicts |

Use one shared school/exhibition workspace. Preserve the existing public,
login-free/no-RLS application-table design. Email is optional contact metadata;
student accounts, email delivery, Excel imports, billing, and access roles are
outside this feature. Retain the Pi's lightweight CV/SQLite architecture and
English-only exam scoring; roster names may contain Unicode.

Archive students, groups, and subjects rather than deleting records referenced by
history. Archived students remain searchable in historical reports but are excluded
from default active rosters and new class assignment audiences. Teachers explicitly
review outstanding assignments when archiving; archive does not erase past zeros
or scores. Correcting a school ID or student name must not detach earlier grades.

## 2. Matching SQLite and Supabase data models

The following is the shared **SQLite version 2 / planned Supabase specification**.
Executable local DDL is in `edge/edge_node/student_schema.py`; Supabase DDL ships
in Milestone 8. SQLite uses `local_` table prefixes; Supabase uses the names
below. New entity IDs are generated client-side as UUIDs for offline creation:
32-character hexadecimal text locally, the equivalent `uuid` in Postgres. Keep
all existing exam/capture IDs and image hashes unchanged.

### Core relationships

| Entity | Required information and relationships |
| --- | --- |
| `students` | `id`, unique `student_code`, `name`, nullable `email`, archive state, creation/update times and revision |
| `classes` | ID, unique class code, name, optional academic-year label, archive state and revision |
| `subjects` | ID, unique subject code, name, archive state and revision |
| `enrollments` | ID, student and class references, joined/left times; at most one active membership per student/class pair |
| `assessments` | Logical exam ID, title, nullable subject reference, due time, closure time, archive state and revision |
| `exams` | Existing immutable layout/key snapshots; add assessment reference, version number, active question/point definitions and optional question-topic labels |
| `exam_assignments` | ID, assessment and student references, assigned time, maximum-point snapshot, nullable withdrawal time/reason; unique student/assessment pair |
| `exam_assignment_classes` | Assignment/class pairs recording the groups through which the student was assigned; unique pair |
| `submissions` | Existing capture provenance plus nullable student and assignment references, identity status, grading status and active grading-revision reference |
| `grading_revisions` | ID, submission/exam-version references, revision number, per-question scores, total/max points, feedback, source, required teacher-correction reason and finalization time |
| `student_link_events` | Submission reference, previous/new student references, time, method and correction reason; append-only identity history |

Keep the current local question-result and image tables. In Supabase these map to
submission answers and image/storage metadata. Local JPEGs remain SQLite BLOBs;
cloud JPEGs remain in `exam-scans`. Both stores use the same stable entity IDs.
Student names/emails are never used as foreign keys or as automatic merge keys.
Email is not unique: two students may share a contact address.

`student_code` remains text, preserving leading zeros. Trim surrounding whitespace
and require uniqueness across the shared roster, including archived profiles.
Preserve case; use exact code matching for identity/import updates. Use
case-insensitive name search only for finding candidates, never auto-linking them.
Current UUID text values represent identity, while school codes remain editable.

Index all referencing foreign-key columns and the query paths for student/exam
history, active class membership, assignment deadlines, review queues, and dirty
sync records. Enforce unique school codes, class/subject codes, assignment pairs,
active memberships, and per-submission revision numbers. Avoid cascade deletion
of student, exam, or grading history. Store UTC timestamps; use the project display
timezone, initially `Africa/Cairo`, in teacher forms and charts.

```mermaid
erDiagram
    STUDENTS ||--o{ ENROLLMENTS : joins
    CLASSES ||--o{ ENROLLMENTS : contains
    SUBJECTS o|--o{ ASSESSMENTS : categorizes
    ASSESSMENTS ||--o{ EXAMS : versions
    ASSESSMENTS ||--o{ EXAM_ASSIGNMENTS : expects
    STUDENTS ||--o{ EXAM_ASSIGNMENTS : receives
    EXAM_ASSIGNMENTS ||--o{ EXAM_ASSIGNMENT_CLASSES : records
    CLASSES ||--o{ EXAM_ASSIGNMENT_CLASSES : targets
    EXAMS ||--o{ SUBMISSIONS : captured_with
    STUDENTS o|--o{ SUBMISSIONS : identified_as
    EXAM_ASSIGNMENTS o|--o{ SUBMISSIONS : attempts
    SUBMISSIONS ||--o{ GRADING_REVISIONS : retains
    SUBMISSIONS ||--o{ STUDENT_LINK_EVENTS : identifies
```

### Logical exams, attempts, and corrections

`local_exams.id` and the existing public `exam_id` continue identifying an immutable
exam version. A new assessment reference identifies the logical exam across
answer-key/rubric versions. Revisions stay under that assessment; explicitly creating
a different exam creates a different assessment. Never infer equivalence from titles.

A rescan/retake is another captured submission. Regrading or correcting the same
capture appends a grading revision; it does not create another attempt. The original
capture report, raw image, automated answers, and previous feedback remain intact.
Teacher edits record a reason and timestamp, validate points against the active
question maxima, and select the approved revision used by progress calculations.
Without authenticated accounts, an optional reviewer label is descriptive metadata,
not a verified identity.

Final means all active questions have scores and required review is complete.
Objective-only exams may finalize automatically when no review is required. A
printed handwriting box alone does not make it an active graded question. Mixed
exams remain pending until their active written questions are graded automatically
or by the teacher. Provisional objective scores stay visible with their scope.

### Migration and compatibility plan

1. Implement and test a consistent backup and transactional schema-v1-to-v2
   migration in Milestone 7.5. Create the new tables and relationships; preserve
   old submission/image IDs, bytes, question results, and original report JSON.
2. Add nullable student/assignment references alongside legacy `student_id` text.
   Do not invent names/emails or manufacture roster entries from old strings.
   Retain unidentified records in the review queue.
3. Give each legacy exam snapshot its own logical assessment and version 1.
   Preserve its ten-question objective grading scope. Allow explicit teacher
   organization of known revisions later; never auto-group by matching titles/keys.
   Initialize grading history from existing results, respecting review flags.
4. Offer exact legacy-code matches during roster-import/link preview. Link only
   teacher-confirmed matches; ambiguity stays unassigned. Linking a historical
   final grade creates its student/exam assignment if needed, using that exam's
   maximum points and leaving unknown historical class context empty.
5. Continue accepting existing `exam_id`/`template_id` requests and free-text
   `student_id`. Add `student_ref` for canonical roster selection. Legacy text
   alone does not silently create/link a student; QR/manual confirmation resolves
   identity. An unlinked grade remains saved but excluded from student aggregates.
6. Reject unsupported schema versions without replacing data. Change
   `user_version` to 2 only after migration succeeds; a failed migration rolls back.
   Publish equivalent Supabase entities before syncing schema-v2 records.

## 3. Roster management and CSV imports

Both dashboards provide active/archived roster search, profile creation/editing,
class/subject management, membership editing, and CSV template download/import.
Required CSV headers are `student_id,name`; `email` is optional. Accept UTF-8 with
or without BOM and standard quoted CSV fields. Default v1 import limits are
**2 MiB / 5000 data rows** to bound work on the Pi. Teachers choose existing target
groups in the import form; the file does not implicitly create groups.

Preview must show new students, proposed field changes, added memberships,
validation errors, and possible links to legacy scans. Existing school codes update
the same student UUID. Missing/blank email cells preserve the stored email; clear
an address deliberately in the profile editor. Import-selected groups add
memberships and never remove other groups. Missing roster rows never delete or
archive existing students.

Reject duplicate codes inside a file, missing IDs/names, invalid nonempty emails,
and ambiguous roster conflicts. Apply nothing until all errors are resolved and
the teacher confirms the preview. Revalidate against current roster revisions and
commit the batch atomically; a stale preview returns for review. Repeating an
unchanged import must not duplicate students, memberships, or grade links. Changing
a school ID is an explicit profile edit, not a CSV rename inferred from name/email.

## 4. Assignment, QR identification, and review

Teachers select an exam and assign it to groups or individual students. Snapshot
eligible students and group context at assignment time; overlapping groups create
one student/exam assignment. Class transfers and later imports do not retroactively
create missing exams. A teacher can explicitly add a newly enrolled student to an
existing assessment or withdraw an assignment with a recorded reason. Withdrawn
assignments do not count in the denominator.

Generate a new printable template version with a QR zone outside ArUco quiet zones
and answer ROIs. Leave old templates usable through manual identification. The
payload is exactly `cap-ai-scanner:student:v1:<32-character student UUID>`: identity
only, without email or other profile fields. Exam selection remains explicit.
Print the student name/code in human-readable form. Use lightweight OpenCV QR
reading on the Pi; no OCR model is needed to identify this code.

A known active QR links the captured submission to its student. With missing,
unreadable, malformed, or unknown QR data, allow confirmed manual roster selection.
If neither resolves identity, preserve the quality-accepted scan, computed grade,
and images in the unassigned queue. A QR/manual-selection mismatch requires teacher
confirmation before linking. Multiple identity candidates never silently choose
one. Archived-student identities require teacher review before a new assignment.
Quality rejection still follows the existing rejection path; an identity problem
is not falsely reported as blur or bad lighting.

The review queue supports selecting/correcting the student and reviewing uncertain
answers. Record identity changes as events; do not rewrite the original capture.
A resolved identity can enter progress only after its grading result is final.
Green feedback means the quality-accepted scan/result was saved, including an
unassigned result; the dashboard separately displays identity/review status.

## 5. Progress and grading policy

For each logical exam, select the student's latest **final attempt**, ordered by
original capture time with stable capture ID as a tie-breaker. For that attempt,
use its approved grading revision. Regrading an older attempt does not make it a
newer attempt. Preserve original capture dates during sync.

The overall percentage is:

`100 * sum(final earned points) / (sum(final possible points) + sum(missing possible points))`

A missing assignment has **no submission** and is past its due time or its exam has
been closed by a teacher. It contributes zero earned points and its assigned
maximum to the denominator. Open/future exams without submissions are excluded.
Pending AI/review results have a submission, so are not missing; show them
separately and exclude them from the final average until finalized. Incomplete
averages are labeled provisional. Zero denominator displays "No final grades"
rather than a fabricated percentage.

An unassigned scan cannot fulfill a named student's assignment until linked.
A closed assignment may therefore show a provisional missing zero while work
in that exam's unassigned queue remains unresolved. Expose that queue count;
teacher linking replaces the missing zero with the eligible final result without
creating another denominator entry.

For example, 80/100 and 10/20 plus a closed missing 10-point exam produce
**90/130 = 69.23%**. An earlier attempt for either exam is not another denominator
entry. Deduplicate assignments across multiple classes. When a new approved exam
version changes possible points, update affected assignments and regrade/finalize
results as an explicit teacher operation; mark affected summaries pending until
that operation is complete, rather than mixing old and new score bases.

Individual profiles show all exam/attempt history, subject/date/group filters,
normalized percentage trends, points-weighted totals, completion/missing/pending
counts, and links to feedback, question answers, and annotated submissions. Show
class comparisons for the same logical exam and assigned cohort, using one final
attempt per student and the same missing/pending policy. Topic/rubric breakdowns
require explicit question-topic/rubric labels; display unavailable data honestly.
Provide student and filtered class CSV/PDF reports with score scope and data
freshness. Counts/statuses accompany averages so missing exams are visible.

## 6. Local/online synchronization and interface plan

Milestone 8 must expand from submission uploads to bidirectional roster, classes,
subjects, memberships, assessments, assignments, identity links, and approved grade
revisions. Use stable IDs, entity revisions, local dirty state and explicit
pending/synced/conflict states. Apply dependency records before their referencing
submissions. Repeated deliveries do not duplicate records, grades, or images.

Concurrent edits against the same base revision preserve local and online versions
in a conflict record. Teachers compare them and choose local, online, or an edited
resolution. Do not use device-clock last-write-wins. Duplicate school codes with
different UUIDs also require explicit reconciliation before publishing changes;
never merge by name/email. Retain queued work while conflicts are unresolved.
Archive/withdraw operations synchronize as retained state, not cascading deletions.

The local dashboard bundles its assets and offers all core tools without internet.
It uses locally available metadata/results and cached images. Sync should download
rosters, assignments and grading metadata needed for progress, with full images
retrieved separately/on demand. Display last successful sync and incomplete
coverage; unavailable or partially downloaded history must not become a false
missing-zero result. Offline views represent the last complete known snapshot,
not a claim that they contain later online edits. A conflict is visible in both
interfaces and is resolved against the current server revision when connected.

Shared interface contract (local roster/import/assignment/review/progress APIs
are implemented; online equivalents, sync conflicts and rich reports are planned):

| Capability | Local API proposal | Online equivalent |
| --- | --- | --- |
| Roster | `GET/POST /students/local`, `GET/PATCH /students/local/{id}`; archive via profile update | Supabase student queries/mutations with revision checks |
| CSV | `POST /students/local/import/preview`, `POST /students/local/import/commit` | Same preview/validation/atomic import behavior |
| Groups/subjects | List/create/edit classes and subjects; membership operations | Matching tables and mutation behavior |
| Assignments | Create/list/withdraw student/exam assignments with cohort snapshots | Matching assignment operations |
| Identification | `POST /submissions/local/{id}/student` with canonical student reference and reason | Same link event and conflict handling |
| Review | Append/finalize a grading revision for a submission | Same correction history; preserve original automatic result |
| Progress | `GET /students/local/{id}/progress` with subject/date/group filters | Equivalent queries/calculation over synchronized records |
| Printing/export | Student QR sheet PDF and student/class CSV/PDF exports | Same data semantics and report layout |
| Sync conflicts | List, compare, and resolve queued conflicts | Server revision checked when applying resolution |

Local and online clients must use the same documented calculations and test
fixtures; implementation languages may differ. Keep the existing no-login/no-RLS
application access model and public image bucket. This specification does not
configure live Supabase resources or introduce email sending.

## 7. Delivery stages and acceptance

- **Completed documentation step:** agreed scope, architecture, UI requirements,
  schema design, agent guidelines and roadmap.
- **Milestone 7.5 (implemented):** student foundation, schema-v2 migration, roster
  and CSV APIs, assignments, QR template/reader, review history and progress logic.
  [Verification and API usage](17-student-foundation.md) cover the local release.
- **Milestone 8:** create matching Supabase schema and bidirectional sync, including
  manual conflict resolution and metadata coverage; keep JPEG upload support.
- **Milestone 9:** integrate heavy scoring/regrading with the same active-question,
  finalization and correction-history rules.
- **Milestones 10/11:** deliver all core roster/import/review/progress tools in the
  local and online dashboards respectively; add rich reports and comparison views.
- **Milestone 12:** validate cross-dashboard parity, held-out accuracy, offline and
  synchronized flows, and cold/warm latency. The measured 1.21 s cold-start gap
  remains open; this documentation does not resolve it.

Acceptance scenarios for implementation:

| Scenario | Expected result |
| --- | --- |
| Import `0012` twice; correct name/email | Same UUID and memberships; leading zeros and prior grades retained |
| Blank email, duplicate row, invalid row or stale preview | Existing email preserved; invalid/stale batch applies no partial changes |
| Same name/email with different school IDs | Separate profiles; no automatic identity merge |
| One student in two assigned groups | One exam expectation/denominator entry; both group contexts retained |
| Student transfers groups | Existing assignments/history unchanged; no invented historical absences |
| Valid/unknown/malformed/multiple QR, legacy sheet, QR/manual mismatch | Correct link or explicit confirmation/unassigned queue; no wrong silent identity |
| Link an old unassigned scan | Original report/image hashes retained; identity event saved; eligible final grade appears in progress |
| Latest attempt, older attempt regraded, teacher correction | Latest final attempt counted once; original results and correction reason remain inspectable |
| Closed assignment and unresolved unassigned work | Provisional missing zero is visible; linking an eligible final result replaces it once |
| 80/100 + 10/20 + overdue missing 10 | 69.23%; open/pending/withdrawn exams do not become missing zeros |
| Archive student or edit school ID | Historical grades remain linked and inspectable |
| Schema migration fails or app restarts | Version/data consistent; no image loss or half-imported roster |
| Offline import/edit/grade/reopen | No internet needed; updates and progress survive restart |
| Sync retry, concurrent edit, partial history pull | No duplicates; explicit teacher conflict resolution; no false missing zeros |
| Run the same fixtures through both dashboards | Matching averages, statuses, attempts, reports and revision choices |

## References

- [Implemented persistence contract and evidence](15-local-persistence.md)
- [Roadmap and phase gates](06-roadmap-and-stages.md)
- [Supabase tables and relationships](https://supabase.com/docs/guides/database/tables)
- [PostgreSQL foreign keys](https://www.postgresql.org/docs/current/ddl-constraints.html#DDL-CONSTRAINTS-FK)
