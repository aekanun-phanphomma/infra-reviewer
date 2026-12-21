# Dockerfile

- build tools, package caches or source code left in the final image (no multi-stage build)
- secrets passed through ARG or ENV, or copied in and deleted in a later layer
- running as root in the final image
- a base image by mutable tag only, with no digest, for something deployed to production
- layer order that breaks caching, such as copying all code before installing packages
- a process that will not receive stop signals (shell form CMD or ENTRYPOINT)
- no HEALTHCHECK where the platform relies on one
