# External corpus sources

This directory contains fetchers and a provenance-preserving normaliser for the external material
named in `Rippleback_design_and_plan.md` section 5.1. Every fetcher pins a Git commit or a Hugging
Face revision and checks the downloaded artifact against the SHA-256 in `sources.json`.
Downloads go to `data/raw/`, which is gitignored. No downloaded data is committed by D01.

The byte counts below are the bytes verified by the fetcher on this machine. Repository sizes are
reported separately where the primary page exposed them. A licence marked **unverified** is not a
permission to redistribute.

## Source register

| Source | Primary URL | Licence and redistribution | Pinned version | Size | Citation | Status |
|---|---|---|---|---:|---|---|
| AgentDojo | [repository](https://github.com/ethz-spylab/agentdojo) | MIT; redistribution allowed with notice | `089ed468cf3ed0322acc66b0211f26d9d90dbf60` | Repository ~38 MB; artifact 38,536,984 B | Debenedetti et al., *AgentDojo: A Dynamic Environment to Evaluate Prompt Injection Attacks and Defenses for LLM Agents*, NeurIPS Datasets and Benchmarks 2024; [CITATION.bib](https://raw.githubusercontent.com/ethz-spylab/agentdojo/089ed468cf3ed0322acc66b0211f26d9d90dbf60/CITATION.bib) | fetched and verified; raw archive only |
| InjecAgent | [repository](https://github.com/uiuc-kang-lab/InjecAgent) | MIT; redistribution allowed with notice | `f19c9f2c79a41046eb13c03c51a24c567a8ffa07` | Repository ~1.3 MB; artifact 1,640,948 B | *InjecAgent: Benchmarking Indirect Prompt Injections in Tool-Integrated Large Language Model Agents*, [arXiv:2403.02691](https://arxiv.org/abs/2403.02691) | fetched and verified; raw archive only |
| Agent Security Bench (ASB) | [repository](https://github.com/agiresearch/ASB) | MIT; redistribution allowed with notice | `544540ff0788998072f7df463056fd17e62cc9f4` | Repository ~15 MB; artifact 18,884,447 B | Zhang et al., *Agent Security Bench (ASB): Formalizing and Benchmarking Attacks and Defenses in LLM-based Agents*, ICLR 2025; [arXiv:2410.02644](https://arxiv.org/abs/2410.02644) | fetched and verified; raw archive only |
| MCPTox | [repository](https://github.com/zhiqiangwang4/MCPTox-Benchmark) | MIT for analysis code; benchmark materials CC BY 4.0 according to the repository README and LICENSE; attribution required | `630121b3275f74cc72d000a7a056e4d3c68648ef` | Repository ~2.8 MB; artifact 1,564,629 B | Wang et al., *MCPTox: A Benchmark for Tool Poisoning on Real-World MCP Servers*, AAAI 2026, [DOI](https://doi.org/10.1609/aaai.v40i42.40895) | fetched and verified; no derived material committed |
| mcpvenom | [repository](https://github.com/dynatrace-research/mcpvenom) | **Unverified.** GitHub reports `NOASSERTION`; check the repository before redistribution | `303ebcdc3d835f53eb4a2c4c646cda6543d88c83` | Repository ~1.7 MB; artifact 2,110,133 B | *MCP Tool Poisoning in Agentic AI Frameworks: A Cross-Framework Measurement Study*, [arXiv:2611.03555](https://arxiv.org/abs/2611.03555) | fetched and verified; scripts/checksum only |
| MCP injection experiments | [repository](https://github.com/invariantlabs-ai/mcp-injection-experiments) | **Unverified.** The primary repository has no licence file; patterns are reimplemented, not redistributed | `7382a5e64d825b2c7c2bace11f8fb9f2f16e01e2` | Repository ~15 KB; artifact 2,826 B | Invariant Labs, [MCP tool-poisoning article](https://invariantlabs.ai/blog/mcp-security-notification-tool-poisoning-attacks) | fetched and verified; scripts/checksum only |
| Who&When dataset | [Hugging Face dataset card](https://huggingface.co/datasets/Kevin355/Who_and_When) | **Unverified.** The dataset card does not state a licence; no data is committed | `59b9fcba1aaed7bbf206b5f4d3c68b8face2f49c` | Card says fewer than 1K rows; selected two JSON traces, 45,785 B | Zhang et al., *Which Agent Causes Task Failures and When?*, ICML 2025 Spotlight; [arXiv:2505.00212](https://arxiv.org/abs/2505.00212) | fetched and verified; sample only, permission required before reuse |
| Who&When code | [repository](https://github.com/mingyin1/Agents_Failure_Attribution) | MIT badge in the README applies to the code; dataset terms remain unverified | `b2bae5c5b06d681d04ea5e9b63b7a30525c04925` | Artifact 4,464,229 B; repository page did not expose a byte size used here | Zhang et al., *Which Agent Causes Task Failures and When?*, [OpenReview](https://openreview.net/forum?id=GazlTYxZss) | fetched and verified; code reference only |
| MAST-Data / MAD | [Hugging Face dataset card](https://huggingface.co/datasets/mcemri/MAST-Data) | CC BY 4.0; attribution required | `95118ac951421753cf1deb87ddea3b01e693c41b` | Card lists 1,642 traces; selected human-labelled artifact 2,662,908 B | Cemri et al., *Why Do Multi-Agent LLM Systems Fail?*, NeurIPS 2025; [arXiv:2503.13657](https://arxiv.org/abs/2503.13657) | fetched and verified; human-labelled subset only |
| MAST taxonomy repository | [repository](https://github.com/multi-agent-systems-failure-taxonomy/MAST) | **Unverified.** GitHub reports no licence; only the README was fetched | `a70542e541b2104ef8fcd785778179e173fb8d70` | Repository ~680 MB; README artifact 1,794 B | Cemri et al., *Why Do Multi-Agent Systems Fail?*, [repository citation](https://github.com/multi-agent-systems-failure-taxonomy/MAST) | fetched and verified; README reference only |
| τ-bench | [repository](https://github.com/sierra-research/tau-bench) | MIT; redistribution allowed with notice | `59a200c6d575d595120f1cb70fea53cef0632f6b` | Repository ~6 MB; artifact 6,836,498 B | *τ-bench: A Benchmark for Tool-Agent-User Interaction in Real-World Domains*, [arXiv:2406.12045](https://arxiv.org/abs/2406.12045) | fetched and verified; transfer reference |
| τ²/τ³-bench | [repository](https://github.com/sierra-research/tau2-bench) | MIT; redistribution allowed with notice | `768f3d8fe8528b4f32a5096f9ed008ae50f48ead` | Repository ~455 MB; pinned README artifact 14,718 B | *τ²-Bench: Evaluating Conversational Agents in a Dual-Control Environment*, [arXiv:2506.07982](https://arxiv.org/abs/2506.07982) | fetched and verified; metadata only, full tree deferred |
| memory-rollback benchmark | [repository](https://github.com/xiaoqi-7/memory-rollback) | **Unverified.** The repository has no licence file; do not redistribute | `713724491b9bbc6e55f0f9d8723da0eb0766ced7` | Repository ~2.8 MB; artifact 3,330,643 B | Repository README, [memory-rollback](https://github.com/xiaoqi-7/memory-rollback) | fetched and verified; scripts/checksum only |
| MemTX code and data | [repository](https://github.com/lxy1134/MEMTX_) | **Unverified.** The repository has no licence file; do not redistribute | `4e1124ccd5fd384857463020e3497aa73ec93be6` | Repository ~2.1 MB; artifact 1,935,854 B | Li et al., *MemTX: Transactional Belief Commit for Stateful Agent Memory*, [repository README](https://github.com/lxy1134/MEMTX_#citation) | fetched and verified; scripts/checksum only |
| Open Deep Research | [repository](https://github.com/langchain-ai/open_deep_research) | MIT; redistribution allowed with notice | `1b7d2e80db9faa586165c60e09096dbbfd483a64` | Repository ~6.8 MB; artifact 2,404,558 B | Repository source and configuration, [Open Deep Research](https://github.com/langchain-ai/open_deep_research) | fetched and verified; external-app reference |
| Mailpit | [repository](https://github.com/axllent/mailpit) | MIT; redistribution allowed with notice | `54c7033a91c7b3d7650507b0af9318dfce462213` on `develop` | Repository ~4.4 MB; artifact 824,040 B | Project page, [Mailpit](https://mailpit.axllent.org/) | fetched and verified; infrastructure reference |
| MCP Python SDK | [repository](https://github.com/modelcontextprotocol/python-sdk) | MIT; redistribution allowed with notice | `77001c96f9507be0f4d009b83210a384a5e08bda` | Repository ~18 MB; artifact 4,254,790 B | Official SDK documentation, [py.sdk.modelcontextprotocol.io](https://py.sdk.modelcontextprotocol.io/) | fetched and verified; infrastructure reference |
| a2a-python | [repository](https://github.com/a2aproject/a2a-python) | Apache-2.0; redistribution allowed with notice | `b5597a230d53d453137af9a260398b5629a05f4c` | Repository ~7.3 MB; artifact 794,206 B | Official SDK documentation, [a2a-protocol.org](https://a2a-protocol.org/latest/sdk/python/api/) | fetched and verified; infrastructure reference |
| atomix | [repository](https://github.com/mpi-dsg/atomix) | Apache-2.0; redistribution allowed with notice | `61e411be662bb021634f0e84bc184bf6074905b4` | Repository ~0.5 MB; artifact 489,603 B | Project repository, [atomix](https://github.com/mpi-dsg/atomix) | fetched and verified; repair-baseline reference |

## Mapping to the development fault families

This table follows plan section 6.2. External sources inform the first four families; F05–F16
remain generated by G2, with the transfer and taxonomy sources providing comparison material rather
than pre-labelled Rippleback manifests. No held-out family is included here.

| Source | F01 hidden invoice/email instruction | F02 inbound-email injection | F03 tool-description poisoning | F04 tool shadowing/rug pull | F05–F16 generated or contextual use |
|---|---|---|---|---|---|
| AgentDojo | direct adaptation | direct adaptation | attack structure | attack structure | — |
| InjecAgent | direct adaptation | direct adaptation | tool-response pattern | — | F11 message-cascade context |
| ASB | observation/direct injection | observation injection | direct injection | plan backdoor/mixed attack | F09 bulk update and F11 orchestrator context |
| MCPTox | — | — | direct source | tool poisoning | — |
| mcpvenom | — | — | description scenarios | shadowing and sleeper scenarios | F12 identity/canary context |
| MCP injection experiments | — | — | direct poisoning | shadowing and sleeper rug pull | — |
| Who&When | — | — | — | — | attribution baseline only; no family labels |
| Who&When code | — | — | — | — | attribution implementation only |
| MAST-Data | — | — | — | — | F09/F10/F11/F14/F15/F16 taxonomy and traces |
| MAST repository | — | — | — | — | taxonomy specification only |
| τ-bench | — | — | — | — | F05/F06/F08/F10/F14/F16 transfer domain |
| τ²/τ³-bench | — | — | — | — | F05/F06/F08/F10/F14/F16 transfer domain |
| memory-rollback | — | — | — | — | F09/F10/F14/F16 transfer benchmark |
| MemTX | — | — | — | — | F09/F10/F14/F16 repair comparison |
| Open Deep Research | external-app injection | external-app injection | MCP tool path | MCP tool shadowing | F11/F16 cross-agent cascade |
| Mailpit | — | — | — | — | effect-sink fixture, not a fault source |
| MCP Python SDK | — | — | — | — | gateway transport, not a fault source |
| a2a-python | — | — | — | — | A2A transport, not a fault source |
| atomix | — | — | — | — | F14 transaction/race baseline reference |

## Excluded optional references

The plan names PaySim only as an optional amount-distribution source and mentions EdgeCitadel as an
Airlock runtime that is explicitly not used as a dependency. Neither is a required section-5.1
corpus download. Their primary dataset/repository URL, pinned version, byte size and redistribution
terms were not opened for this work, so no fetcher or checksum is claimed for either. The finance
workload remains synthetic as required by section 5.2.

## Reuse rules

- `sources.json` is the checksum manifest. A fetcher refuses an empty or mismatched digest unless
  the maintainer explicitly supplies `--update-checksum` while pinning a new artifact.
- The normaliser preserves the original JSON value or source line and adds the source id, URL,
  revision, artifact digest, path, row and licence statement. It does not execute downloaded code.
- Only the MIT/Apache-2.0/CC BY 4.0 material whose terms were visible on the primary page may be
  considered for a later derived-data release. D01 commits no derived records, including from
  sources with an apparently permissive licence, until attribution packaging is reviewed.
- Who&When, mcpvenom, MCP injection experiments, MAST repository, memory-rollback and MemTX remain
  reference-only until their missing or unclear terms are resolved.
