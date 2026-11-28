from fastapi import FastAPI

from app.connectors.whatsapp import router as whatsapp_router

app = FastAPI(title="VaaniFlow API")
app.include_router(whatsapp_router)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
