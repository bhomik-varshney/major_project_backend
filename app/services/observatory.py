"""Read-only projections of existing workflow state; never starts an agent."""
from sqlalchemy import select
from app.db.models import (DocumentExtraction, MatchingRun, SkillGapRun, ApplicationRecord,
                           ApplicationEvent, CoverLetterVersion, TailoredResumeVersion)


def state(status, active=False):
    if status in {'failed', 'validation_failed', 'needs_correction'}: return 'Failed'
    if status in {'cancelled', 'rejected'}: return 'Cancelled'
    if status == 'queued': return 'Queued'
    if status in {'retrying', 'retry'}: return 'Retrying'
    if status in {'awaiting_review', 'needs_review', 'needs_user_review', 'needs_submission_approval', 'waiting_for_user', 'preview_ready', 'waiting_for_signature'}: return 'Waiting for approval'
    if active: return 'Active'
    if status in {'completed', 'partial', 'partially_completed', 'verified', 'approved', 'attached', 'replaced',
                  'tracking_active', 'recruiter_review', 'assessment', 'interview', 'offer', 'submitted', 'prefilled', 'manual_handoff'}: return 'Completed'
    return 'Idle'


def stamp(value): return value.isoformat() if value else None


def snapshot(db, user_id):
    def latest(model, lease):
        return db.scalar(select(model).where(model.user_id == user_id)
                         .order_by(lease.is_not(None).desc(), model.created_at.desc()).limit(1))
    resume = latest(DocumentExtraction, DocumentExtraction.active_document)
    match = latest(MatchingRun, MatchingRun.active_user)
    gap = latest(SkillGapRun, SkillGapRun.active_user)
    application = latest(ApplicationRecord, ApplicationRecord.active_operation)
    cover = latest(CoverLetterVersion, CoverLetterVersion.active_operation)
    tailoring = latest(TailoredResumeVersion, TailoredResumeVersion.active_operation)

    def agent(key, name, row, path, active=False):
        status = state(row.status, active) if row else 'Idle'
        updated = (getattr(row, 'updated_at', None) or getattr(row, 'completed_at', None) or row.created_at) if row else None
        result = dict(id=key, name=name, status=status, task=row.stage.replace('_', ' ') if row else 'No run recorded yet.',
                      progress=None, updated_at=stamp(updated), run_id=row.id if row else None,
                      source='saved_workflow_state', href=path, events=[])
        if row:
            result['events'] = [dict(type=str(t.get('status', 'recorded')), message=str(t.get('name') or t.get('stage') or 'Workflow task'), timestamp=None)
                                for t in getattr(row, 'tasks', [])[-6:]]
            if row.error_code: result['error_code'] = row.error_code
        if row and isinstance(row, (ApplicationRecord, CoverLetterVersion, TailoredResumeVersion)):
            app_id = row.id if isinstance(row, ApplicationRecord) else row.application_id
            query = select(ApplicationEvent).where(ApplicationEvent.application_id == app_id)
            if isinstance(row, ApplicationRecord):
                query = query.where(ApplicationEvent.payload['cover_letter_id'].as_string().is_(None),
                                    ApplicationEvent.payload['tailored_resume_id'].as_string().is_(None))
            if isinstance(row, CoverLetterVersion): query = query.where(ApplicationEvent.payload['cover_letter_id'].as_string() == row.id)
            if isinstance(row, TailoredResumeVersion): query = query.where(ApplicationEvent.payload['tailored_resume_id'].as_string() == row.id)
            events = db.scalars(query.order_by(ApplicationEvent.seq.desc()).limit(6)).all()
            # Only presentation metadata; never form values, document evidence or private answers.
            result['events'] = [dict(type=e.type, message=str(e.payload.get('stage') or e.type.replace('_', ' ').lower()), timestamp=stamp(e.created_at)) for e in reversed(events)]
            if events:
                result['updated_at'] = stamp(events[0].created_at)
                result['source'] = 'application_ag_ui_events_and_saved_state'
                if active and events[0].type == 'RETRY': result['status'] = 'Retrying'
                completed, total = events[0].payload.get('completed'), events[0].payload.get('total')
                if isinstance(completed, (int, float)) and isinstance(total, (int, float)) and total > 0 and 0 <= completed <= total:
                    result['progress'] = round(100 * completed / total)
        return result

    app_href = '/applications'
    agents = [agent('resume', 'Resume Intelligence Agent', resume, '/documents', bool(resume and resume.active_document)),
              agent('search', 'Job Search Agent', match, '/matches', bool(match and match.active_user)),
              agent('ranking', 'Ranking Agent', match, '/matches', bool(match and match.active_user)),
              agent('gap', 'Skill Gap Agent', gap, '/skill-gaps', bool(gap and gap.active_user)),
              agent('application', 'Application Preparation Agent', application, app_href, bool(application and application.active_operation)),
              agent('cover', 'Cover Letter Agent', cover, '/cover-letters' + ('?application=' + cover.application_id if cover else ''), bool(cover and cover.active_operation)),
              agent('tailoring', 'Resume Tailoring Agent', tailoring, '/resume-tailoring' + ('?application=' + tailoring.application_id if tailoring else ''), bool(tailoring and tailoring.active_operation)),
              agent('orchestrator', 'Career Orchestrator', None, '/dashboard')]
    agents[-1]['task'] = 'Individual workflows are coordinated locally. No independent career-orchestrator run is recorded.'
    if resume and agents[0]['status'] == 'Waiting for approval': agents[0]['task'] = 'Extraction saved. Review the extracted facts before confirming your profile.'
    # Search and ranking are stages of one matching run, not two concurrent agents.
    if match:
        ranking_started = match.status in {'calibrating', 'calculating_baseline', 'calculating_hybrid', 'generating_explanations', 'validating'}
        retrieval_done = ranking_started or match.status in {'completed', 'partial'}
        if match.active_user:
            agents[1].update(status='Completed' if retrieval_done else state(match.status, True), task='Candidate retrieval finished.' if retrieval_done else match.stage.replace('_', ' '))
            agents[2].update(status='Active' if ranking_started else 'Queued', task=match.stage.replace('_', ' ') if ranking_started else 'Waiting for candidate retrieval in this matching run.')
        elif match.status == 'failed' and not any('hybrid' in str(t.get('stage', '')) for t in match.tasks):
            agents[2].update(status='Idle', task='Matching failed before a ranking result was saved.')
    return {'agents': agents, 'transport': 'SSE state snapshots with existing AG-UI event metadata',
            'progress_policy': 'Percentages appear only when an event supplies completed and total.'}
