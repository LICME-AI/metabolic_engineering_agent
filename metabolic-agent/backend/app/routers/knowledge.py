"""Authenticated metadata for request pinning; publication remains local-only."""
from fastapi import APIRouter, Depends, Response

from ..security import current_user
from ..knowledge.releases.selection import release_dependency

router=APIRouter(prefix='/api/knowledge',tags=['knowledge'],dependencies=[Depends(current_user)])


@router.get('/release')
def release(response: Response,bundle=Depends(release_dependency)):
    response.headers['Cache-Control']='no-store'
    return bundle.model_dump() if bundle is not None else {'mode':'pinned'}
