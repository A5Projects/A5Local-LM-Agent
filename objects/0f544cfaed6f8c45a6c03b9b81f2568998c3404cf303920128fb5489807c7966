"""User controls for contained video jobs; no package installation API."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from . import db, skills, video
from .config import load_settings
from .skill_api import local_control

router = APIRouter()


def settings_for(chat_id):
    if not db.get_chat(chat_id):
        raise HTTPException(404, 'Chat not found.')
    return db.workspace_settings_for_chat(chat_id)


def wrap(function, *args):
    try:
        return function(*args)
    except (ValueError, RuntimeError, OSError, KeyError) as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get('/api/video/status')
async def status():
    settings = load_settings()
    try:
        video.blender_assets.executable(settings)
        blender_ready = video.blender_assets.DRIVER.is_file()
    except (ValueError, OSError):
        blender_ready = False
    return {**video.runtime_status(), 'enabled': settings.allow_video_tools, 'execution_enabled': settings.allow_execution_tools,
            'blender_ready': blender_ready,
            'blender_enabled': settings.allow_blender_tools}


@router.post('/api/video/skill', dependencies=[Depends(local_control)])
def enable_skill():
    skills.save_source(str(video.RUNTIME / 'skills'), True, True)
    return {'ok': True}


@router.get('/api/video/chats/{chat_id}')
async def jobs(chat_id: str):
    return {'jobs': video.list_jobs(chat_id, settings_for(chat_id))}


@router.post('/api/video/chats/{chat_id}', dependencies=[Depends(local_control)])
async def start(chat_id: str, payload: video.VideoRequest):
    return video.public(wrap(video.start, settings_for(chat_id), chat_id, payload))


@router.post('/api/video/jobs/{job_id}/cancel', dependencies=[Depends(local_control)])
async def cancel(job_id: str, chat_id: str):
    job = wrap(video.get, job_id, chat_id, settings_for(chat_id))
    return await video.cancel(job['id'])


@router.delete('/api/video/jobs/{job_id}', dependencies=[Depends(local_control)])
async def delete(job_id: str, chat_id: str):
    return wrap(video.delete, job_id, chat_id, settings_for(chat_id))


@router.get('/api/video/jobs/{job_id}/artifacts/{name}')
async def artifact(job_id: str, name: str, chat_id: str):
    job = wrap(video.get, job_id, chat_id, settings_for(chat_id))
    if name not in job.get('artifact_names', []):
        raise HTTPException(404, 'Unknown video artifact.')
    path = video.job_path(job_id) / 'artifacts' / name
    video.execution.no_links(video.job_path(job_id), path)
    return FileResponse(path)
