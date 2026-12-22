"""python -m wasel  starts the site on http://localhost:8800"""
import uvicorn

if __name__ == "__main__":
    uvicorn.run("wasel.web:app", host="127.0.0.1", port=8800)
