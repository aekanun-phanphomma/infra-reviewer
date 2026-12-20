# Docker Compose

- databases or caches published to the host when only other services use them
- data that is lost when a container is removed
- `depends_on` used as if it waits for the service to be ready
- services on one network that should not reach each other
