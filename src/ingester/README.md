ingester service

- Purpose: data ingestion job(s) for the project
- Placeholders: `main.py`, `requirements.txt`
- Mounts: expects `/secrets` and `/data` mounts when run via docker-compose

Next steps:
- Add ingestion logic to `main.py`
- Add required libraries to `requirements.txt`
