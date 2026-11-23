# ADR-001: NATS JetStream over Kafka for Event Bus

## Status: Accepted

## Context

The platform requires a persistent, replayable event bus for inter-service communication. The two main candidates are Apache Kafka and NATS JetStream.

## Decision

Use NATS JetStream.

## Rationale

| Factor | NATS JetStream | Apache Kafka |
|--------|---------------|--------------|
| Latency | <1ms typical | 2-5ms typical |
| Operational complexity | Single binary, minimal config | ZooKeeper/KRaft, topic management |
| Message volume ceiling | ~100K msg/s (sufficient for trading) | Millions msg/s |
| Replay capability | Full replay from any point | Full replay |
| Consumer groups | Built-in durable consumers | Built-in consumer groups |
| Exactly-once | At-least-once + idempotency | Exactly-once transactions |

For a single-operator trading platform with ~20 services processing <10K events/second, NATS JetStream provides equivalent functionality with significantly lower operational overhead.

## Consequences

- Simpler deployment (single NATS binary vs Kafka + ZooKeeper/KRaft)
- Lower latency for the risk-critical signal chain
- If message volume exceeds NATS capacity (unlikely for trading), migration to Kafka is possible via the event envelope abstraction
