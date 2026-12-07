---
heading: For someone deploying
title: "Changed: doctor's AWS Systems Manager refusals are GB-616, which names what to install"
---

When a run connects through AWS Systems Manager and `goatbuilder doctor` refuses
`python:aws-ssm` (boto3 or botocore missing from the Python ansible-playbook runs on) or
`tool:session-manager-plugin`, the row now carries GB-616. `goatbuilder explain GB-616`
names both installs: `<that Python> -m pip install -r ops/ansible/requirements.txt`, and
the AWS Session Manager plugin.
