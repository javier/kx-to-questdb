# Infrastructure (example)

Copy to `local/INFRA.md` (gitignored) and fill in your own values. Never commit
the real file: it holds account, instance and key names.

## Test host

The TAQ results in this repository ran on one Ubuntu 24.04 host with 4 vCPUs,
16 GB of memory and a 200 GB disk, with QuestDB 10.2 in Docker
(`scripts/setup-playground.sh` installs it, uv and the benchmark repository).

| Item | Value |
|---|---|
| Cloud account / profile | `<account>` / `<cli-profile>` |
| Region | `<region>` |
| Instance id | `<instance-id>` |
| Instance type | `<type>` (4 vCPU, 16 GB was enough for TAQ `tiny`) |
| Disk | `<size>` GB |
| Security group | `<group>`: allow port 9000 only from your own address |
| SSH key | `<key-name>` (`~/.ssh/<key>.pem`) |

```bash
ssh -i ~/.ssh/<key>.pem ubuntu@<host>
```

## Web Console and the QuestDB MCP through an SSH tunnel

Browsers block a console page served from a public address from reaching
the MCP bridge on 127.0.0.1 (Private Network Access). Open the console
through a tunnel instead:

```bash
ssh -N -L 19000:localhost:9000 -i ~/.ssh/<key>.pem ubuntu@<host>
```

then use `http://localhost:19000`.

## kdbmig.json for a remote runner

```json
{"host": "localhost:9000",
 "remote": {"ssh": ["ssh", "-i", "~/.ssh/<key>.pem", "ubuntu@<host>"], "dir": "/data/work/kdbmig"}}
```
