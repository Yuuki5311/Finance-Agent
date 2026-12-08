import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from finance_agent.api.activity import ActivityLogMiddleware
from finance_agent.api.routes import (
    admin,
    auth,
    health,
    invites,
    jobs,
    limit_up,
    my_activity,
    stock_groups,
    strategies,
)

app = FastAPI(title="Finance Agent API")

_default_origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:5174",
    "http://127.0.0.1:5174",
    "http://8.134.181.101",
]
_extra = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
# Added first => innermost: sees the real response; CORS stays outermost.
app.add_middleware(ActivityLogMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[*_default_origins, *_extra],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(auth.router)
app.include_router(invites.router)
app.include_router(jobs.router)
app.include_router(strategies.router)
app.include_router(stock_groups.router)
app.include_router(limit_up.router)
app.include_router(admin.router)
app.include_router(my_activity.router)
