"""Read-only Compose configuration audit. No containers or credentials are printed."""
import argparse
import json
import os
import re
import subprocess
from urllib.parse import urlsplit
from dotenv import dotenv_values

from b01_index import BASE, ROOT, config, check, write_json


def render(args, env):
    result = subprocess.run(["docker", "compose", *args, "config", "--format", "json"],
                            cwd=ROOT, capture_output=True, env=env)
    check(result.returncode == 0, "Compose configuration unavailable")
    return json.loads(result.stdout)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run", required=True)
    run = ap.parse_args().run
    check(re.fullmatch("[a-z0-9][a-z0-9_-]{0,60}", run), "run")
    out = BASE/run
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    current = render([], os.environ)
    env = dotenv_values(ROOT/".env")
    services = current["services"]
    cfg = config(env)
    roles = ["backend", "worker"]
    matches = {role: config(services[role]["environment"]) == cfg for role in roles}
    image = services["worker"]["image"]
    profile = dict(matches_dotenv=matches,
        same_backend_worker_image=services["backend"]["image"] == image,
        postgres_16_alpine=services["postgres"]["image"] == "postgres:16-alpine",
        redis_7_alpine=services["redis"]["image"] == "redis:7-alpine",
        hy3_tokenhub=all(s.get("OPENAI_MODEL", "").lower() == "hy3" and
                      urlsplit(s.get("OPENAI_BASE_URL", "")).hostname == "tokenhub.tencentmaas.com"
                      for s in [env]+[services[k]["environment"] for k in roles]))
    # Write only inert test settings under the private run. No daemon operations.
    project = "b01-"+run.replace("_", "-")
    path = out/"compose-check.env"
    values = dict(POSTGRES_DB="b01_fixture", POSTGRES_USER="b01_fixture",
                  POSTGRES_PASSWORD="offline-placeholder", PYCODE_API_PORT="28001", PYCODE_WEB_PORT="28002",
                  PYCODE_EMBEDDING_ENABLED="false", PYCODE_RETRIEVAL_MODE="keyword",
                  PYCODE_BACKEND_IMAGE=project+"-backend", PYCODE_FRONTEND_IMAGE=project+"-frontend",
                  PYCODE_ENV_FILE=path.relative_to(ROOT).as_posix())
    with path.open("x", encoding="utf-8") as stream:
        for k, v in values.items():
            stream.write(f"{k}={v}\n")
    isolated = render(["--env-file", str(path), "-p", project, "-f", "compose.yaml"],
                      {k:v for k,v in os.environ.items() if not k.startswith(
                          ("COMPOSE_", "PYCODE_", "POSTGRES_", "OPENAI_"))})
    for resource in ("volumes", "networks"):
        daily = {x["name"] for x in current[resource].values()}
        check(all(not x.get("external") and x["name"].startswith(project+"_")
              and x["name"] not in daily for x in isolated[resource].values()), resource)
    check(isolated["name"] == project and current["name"] != project, "project name")
    for role in roles+["beat", "migrate"]:
        service = isolated["services"][role]
        settings = service["environment"]
        db = urlsplit(settings["DATABASE_URL"])
        check(db.hostname == "postgres" and db.path == "/b01_fixture" and
              urlsplit(settings["REDIS_URL"]).hostname == "redis" and
              settings["PYCODE_EMBEDDING_ENABLED"] == "false" and
              not any(k.startswith("OPENAI_") for k in settings), "test destinations")
        check(service["image"] != image, "test image")
    published = lambda c: {str(p["published"]) for s in c["services"].values() for p in s.get("ports", [])}
    check(published(isolated) == {"28001", "28002"} and
          not published(isolated) & published(current), "port overlap")
    check(all(v["type"] == "volume" and v["source"] in isolated["volumes"]
              for s in isolated["services"].values() for v in s.get("volumes", [])), "mount")
    write_json(out/"compose-audit.json", dict(config_only=True, current=profile,
               test_project_distinct=True, test_ports=[28001,28002], test_volumes_distinct=True,
               test_network_distinct=True, test_services_local=True, test_models_disabled=True,
               live_isolation_verified=False))


if __name__ == "__main__":
    main()
