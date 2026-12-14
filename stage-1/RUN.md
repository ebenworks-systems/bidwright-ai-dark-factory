# Exposure service, stage 1

Build and run (no manual setup; the image needs no network at run time):

    docker build -t exposure-stage1 .
    docker run --rm -e PORT=8080 -p 8080:8080 exposure-stage1

Check:

    curl -i http://localhost:8080/health

State is kept in `/app/data/state.json` inside the container. It is written
before each successful response, so it survives a restart of the container.
