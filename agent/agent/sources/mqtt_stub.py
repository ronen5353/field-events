from agent.sources.base import Emit, SourceConfig, register


@register("mqtt")
class MqttSource:
    """SKELETON: subscribe to an MQTT broker topic (typical for IoT sensor fleets).

    Planned implementation (e.g. with `aiomqtt`):
      * connect over TLS (port 8883) with a per-agent client certificate (mTLS) - the broker
        authenticates each device, so no HMAC is needed on this path
      * subscribe with QoS 1 (at-least-once) to config.option("topic"), e.g. "sensors/+/alarms"
      * for each message: parse JSON -> NormalizedEvent -> await emit(...)
      * ack the message only after emit() returns (the event is then safely in the outbox)
      * reconnect with backoff on broker disconnects
    """

    def __init__(self, config: SourceConfig):
        self.config = config

    async def run(self, emit: Emit) -> None:
        raise NotImplementedError("MQTT source is a skeleton - see docstring")
