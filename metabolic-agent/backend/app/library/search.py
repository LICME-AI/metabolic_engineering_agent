"""Compatibility entry point for callers that only need passage hits."""
from .passages import ranked_sources
from .ranked import build_plan


def sources(library,corpus,query,limit=5,paper=None,host=None,product=None,featured=False):
    library.assert_current()
    plan=build_plan(library,query)
    hits,_=ranked_sources(library,corpus,plan,min(limit,20),
                          dict(paper=paper,host=host,product=product,featured=featured))
    library.assert_current()
    return hits
