from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from finance_agent.api.routes import auth, health, jobs, stock_groups, strategies

app = FastAPI(title="Finance Agent API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(auth.router)
app.include_router(jobs.router)
app.include_router(strategies.router)
app.include_router(stock_groups.router)
