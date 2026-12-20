# Dockerfile

- build tools or source code left in the final image
- secrets passed through ARG or ENV
- layer order that breaks caching, such as copying all code before installing packages
- a process that will not receive stop signals
