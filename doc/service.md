# Pixel control requests and replies

These examples use the [example installation](../examples/installation.toml).
Each request is followed by the command result. A queued test will
start on the next frame. Check the lights to confirm delivery.

## Queue a one-second test at 30 percent

```jsonl
{"type":"request","command":"test","params":{"level":30.0,"duration":1.0}}
{"state": "queued", "level": 30.0, "duration": 1.0}
```

## Set master level to 0.30 on a scale from 0 to 1

```jsonl
{"type":"request","command":"master_level","params":{"level":0.3}}
"ok"
```

## Enter blackout

```jsonl
{"type":"request","command":"blackout","params":{}}
"ok"
```

## Request a test during blackout

```jsonl
{"type":"request","command":"test","params":{}}
{"type":"error","message":"select an animation before testing during blackout","code":"rejected","outcome":"unknown","details":{}}
```
