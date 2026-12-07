# GraphHopper 11.1 for TheBackpacker (walking only). Multi-arch: works on
# Oracle's Arm (Ampere A1) servers and on x86.
FROM eclipse-temurin:21-jre

ARG GH_VERSION=11.1
WORKDIR /app
ADD https://github.com/graphhopper/graphhopper/releases/download/${GH_VERSION}/graphhopper-web-${GH_VERSION}.jar /app/graphhopper.jar
COPY config/graphhopper.yml /app/config/graphhopper.yml

# data/<city>.osm.pbf comes from the shared ./data volume (built by the api
# container: `docker compose run --rm api make data zones`).
# The graph is built on first start into /app/graph-cache (a named volume).
ENV JAVA_OPTS="-Xmx3g"
EXPOSE 8989
CMD ["sh", "-c", "exec java $JAVA_OPTS -Ddw.server.application_connectors[0].bind_host=0.0.0.0 -jar /app/graphhopper.jar server /app/config/graphhopper.yml"]
