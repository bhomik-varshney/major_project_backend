import json
import pytest
from sqlalchemy import select
from app.db.models import User, ApplicationRecord, ApplicationEvent, TailoredResumeVersion
from app.services.observatory import state


@pytest.mark.parametrize('status,active,expected', [
    ('job_selected',False,'Idle'), ('queued',True,'Queued'), ('preparing',True,'Active'),
    ('needs_review',False,'Waiting for approval'), ('completed',False,'Completed'),
    ('failed',False,'Failed'), ('retrying',True,'Retrying'), ('cancelled',False,'Cancelled'),
    ('preview_ready',False,'Waiting for approval'), ('waiting_for_signature',False,'Waiting for approval'),
])
def test_status_projection(status, active, expected):
    assert state(status,active)==expected


def test_empty_observatory_is_truthful_and_stream_uses_same_snapshot(client):
    response=client.get('/api/v1/dashboard/observatory')
    assert response.status_code==200
    data=response.json()
    assert len(data['agents'])==8
    assert all(a['status']=='Idle' and a['progress'] is None and not a['run_id'] for a in data['agents'])
    streamed=client.get('/api/v1/dashboard/events?follow=false')
    assert streamed.status_code==200 and 'text/event-stream' in streamed.headers['content-type']
    wire=json.loads(next(line[6:] for line in streamed.text.splitlines() if line.startswith('data: ')))
    assert wire=={'type':'STATE_SNAPSHOT','snapshot':data}


def test_stream_projects_owned_events_and_updated_workflow_without_private_fields(client, application):
    with application.state.session_factory() as db:
        user=db.scalar(select(User));other=User();db.add(other);db.flush()
        def record(owner, identity):
            row=ApplicationRecord(user_id=owner,job_id=identity,job_identity=identity,job_snapshot={'title':'Synthetic role'},
                profile_revision=1,candidate_hash='a'*64,candidate_snapshot={},status='preparing',stage='Preparing application',active_operation='operation')
            db.add(row);db.flush();return row
        row=record(user.id,'own');private=record(other.id,'other')
        db.add(ApplicationEvent(application_id=row.id,seq=1,type='RETRY',payload={'stage':'Retrying form discovery','private_answer':'NEVER EXPOSE THIS','completed':1,'total':4}))
        db.add(ApplicationEvent(application_id=row.id,seq=2,type='RUN_FINISHED',payload={'cover_letter_id':'separate-workflow','stage':'Separate letter generation'}))
        db.add(ApplicationEvent(application_id=private.id,seq=1,type='RUN_STARTED',payload={'stage':'OTHER USER SECRET'}))
        db.commit();id=row.id
    response=client.get('/api/v1/dashboard/observatory');data=response.json()
    agent=next(a for a in data['agents'] if a['id']=='application')
    assert agent['status']=='Retrying' and agent['progress']==25
    assert agent['events'][-1]['type']=='RETRY'
    assert 'NEVER EXPOSE' not in response.text and 'OTHER USER SECRET' not in response.text
    with application.state.session_factory() as db:
        row=db.get(ApplicationRecord,id);row.status='needs_user_review';row.active_operation=None
        db.add(ApplicationEvent(application_id=id,seq=3,type='USER_APPROVAL_REQUEST',payload={'stage':'Review prepared fields'}));db.commit()
    wire=client.get('/api/v1/dashboard/events?follow=false').text
    assert 'Waiting for approval' in wire and 'Review prepared fields' in wire


def test_observatory_requires_session(application):
    from fastapi.testclient import TestClient
    with TestClient(application, headers={'X-Workspace-Client':'careeros-web'}) as connection:
        assert connection.get('/api/v1/dashboard/observatory').status_code==401
        assert connection.get('/api/v1/dashboard/events?follow=false').status_code==401


def test_open_stream_delivers_changed_state_without_reconnecting(client, application):
    import asyncio
    from types import SimpleNamespace
    from app.api.dashboard import dashboard_events
    with application.state.session_factory() as db:
        user=db.scalar(select(User))
        row=ApplicationRecord(user_id=user.id,job_id='live',job_identity='live',job_snapshot={},profile_revision=1,
                              candidate_hash='a'*64,candidate_snapshot={},status='queued',stage='Queued',active_operation='live')
        db.add(row);db.commit();id=row.id;user_id=user.id
    async def verify():
        async def connected(): return False
        request=SimpleNamespace(app=application,is_disconnected=connected)
        response=await dashboard_events(request,True,SimpleNamespace(id=user_id))
        first=await anext(response.body_iterator)
        assert '"status": "Queued"' in first
        with application.state.session_factory() as db:
            row=db.get(ApplicationRecord,id);row.status='preparing';row.stage='Preparing factual application';db.commit()
        second=await anext(response.body_iterator)
        assert '"status": "Active"' in second and 'Preparing factual application' in second
        await response.body_iterator.aclose()
    asyncio.run(verify())
