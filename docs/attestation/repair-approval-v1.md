# Repair approval record, version 1

The format of the signed record ddra makes of an approved push. What it is for, how to turn it on and what it does not
prove: [ATTESTATION.md](../ATTESTATION.md). This page is what the `predicateType` of a record points at. A change of the
fields gets a new page with a new version; this one stays.

`predicateType`: `https://github.com/ivgenich/durable-upgrade-agent/blob/main/docs/attestation/repair-approval-v1.md`

## The layers

1. **Envelope: DSSE v1.0.2** ([protocol](https://github.com/secure-systems-lab/dsse/blob/v1.0.2/protocol.md),
   [envelope](https://github.com/secure-systems-lab/dsse/blob/v1.0.2/envelope.md)). `payloadType` is
   `application/vnd.in-toto+json`. The signature is Ed25519 over the pre-authentication encoding (PAE) of the type and the
   payload bytes. `keyid` is `sha256:` and the lowercase hex SHA-256 of the public key in DER form (SubjectPublicKeyInfo).
2. **Statement: in-toto Statement v1** ([spec](https://github.com/in-toto/attestation/blob/main/spec/v1/statement.md)), with
   the fields `_type` (`https://in-toto.io/Statement/v1`), `subject`, `predicateType` and `predicate`. One subject: the pushed
   commit, as `{"name": "<owner/name>", "digest": {"gitCommit": "<commit id>"}}`.
3. **Predicate:** the fields below.

A file with several records has one envelope on each line (JSON Lines).

## The predicate

```json
{
  "repository": "acme/widget",
  "pullRequest": 7,
  "runId": "ddra:v1:acme/widget:7:<approved head>",
  "approvedHead": {"gitCommit": "<commit id>"},
  "pushedCommit": {"gitCommit": "<commit id>"},
  "patch": {
    "algorithm": "ddra-patch-v1",
    "sha256": "<hex>",
    "files": [{"path": "src/greet.js", "bytes": 18, "sha256": "<hex>"}]
  },
  "approval": {
    "policy": "approve_first",
    "approver": {"login": "maintainer", "githubUserId": 41},
    "commentId": 1234,
    "recordedAt": "2026-12-23T10:00:00Z"
  },
  "evidence": [
    {"kind": "check_output", "label": "patched", "sha256": "<hex>",
     "facts": {"exitCode": 0, "timedOut": false, "installFailed": false}}
  ],
  "checkImage": "node:24@sha256:<hex>",
  "signer": {"ddraVersion": "0.8.0", "workflowVersion": "ddra-11"},
  "signedAt": "2026-12-23T10:01:00Z"
}
```

Every field is required. Times are UTC, in whole seconds.

| Field | Meaning |
|---|---|
| `repository`, `pullRequest` | Where the pull request is. |
| `runId` | ddra's id of the run. It holds the repository, the pull request and the head; a later run of the same head ends in `:g<n>`. |
| `approvedHead` | The head of the pull request the patch was made for and approved on. |
| `pushedCommit` | The commit ddra pushed: the same id as the subject. Its only parent is `approvedHead`. |
| `patch.files` | Every changed file: `path`, size in `bytes`, `sha256` of the whole new content. No content. |
| `patch.sha256` | The patch hash: the value the approver named in `/ddra approve <hash>`. |
| `patch.algorithm` | How it is worked out: `ddra-patch-v1`, below. |
| `approval.policy` | Always `approve_first`: a person approved. A push without a person's approval gets no record. |
| `approval.approver` | The GitHub `login` and the `githubUserId`. A login can change hands, the id cannot. |
| `approval.commentId` | The id of the GitHub comment with the approval. |
| `approval.recordedAt` | When ddra read the approval again and recorded it, before the first try of the push. An unclear answer from GitHub can put the push up to a day later. It is **not** the time of the comment: ddra does not keep that. |
| `evidence` | The run's evidence rows: `kind`, `label`, the `sha256` of the row's content, and a few plain `facts`. |
| `checkImage` | The container image the tests with the patch ran in, or `null` when it was not recorded (checks made before v0.8.0). For npm it is an image with its digest. For Python it is the tag ddra gave the image it built, which means nothing on another host. |
| `signer` | `ddraVersion` and `workflowVersion` of the ddra that **made the record**. The run itself may have been done by an older one. |
| `signedAt` | The clock of the signing host. No outside party confirms it. |

**The facts.** `check_output` (labels `base`, `head`, `patched`): `exitCode`, `timedOut`, `installFailed` of the tests on the
base, on the head and on the head with the patch. `gate_findings`: `findings`, the codes of the automatic checks that
reported something the approver was shown. `edge_inputs`: `state` of the release-notes check. Others have none.

**The sha256 of an evidence row** is over its JSON content with sorted keys, `,` and `:` as separators and non-ASCII
characters escaped. The content stays in ddra's database. Whoever is shown a row can check it against the record.

## The patch hash, `ddra-patch-v1`

SHA-256 over every changed file, in the order of the paths (by Unicode code point). For each file: the length of the path
in bytes (8 bytes, big-endian), the path in UTF-8, the length of the content (8 bytes, big-endian), the content. It
covers paths and contents. It does not cover file modes.

## Rules for a verifier

1. Verify a DSSE signature with a public key you got from the operator by another way than the record. `keyid` is only a
   hint and is not signed.
2. Read the payload bytes that were verified, and no other copy of them.
3. **Refuse a field this page does not name, a missing field, a repeated JSON key and a wrong type.** This is stricter than
   the in-toto default, which ignores unknown fields.
4. Refuse a record whose parts do not agree: the subject and `pushedCommit`; `runId` and `repository`, `pullRequest`,
   `approvedHead`; the `patch`/`patch` evidence row, whose content is
   `{"files": {"<path>": {"bytes": n, "sha256": "<hex>"}}, "patch_sha256": "<hex>"}`.
5. With the commit at hand: its only parent is `approvedHead`; exactly the listed files differ; each is a regular file with
   the listed size and hash; none is deleted; no mode changed; an added file has mode 100644; the patch hash is the one
   stated.

`ddra-admin attest verify` does 1 to 4, and 5 with `--repo-dir`.
