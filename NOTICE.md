# Third-party notices

The MemTrellis source code is MIT licensed (see `LICENSE`) and has no required third-party dependencies.

## Benchmark data quoted in reports

Files in `reports/benchmarks/` include question identifiers and short excerpts (questions' reference answers and model
answers to them) from these datasets. The datasets themselves are **not** included in this repository. Both are listed
as MIT licensed on their dataset pages (checked 2026-11-27); check their current terms before redistributing data.

- **LongMemEval (cleaned)** - https://github.com/xiaowu0162/LongMemEval,
  https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned
- **MemoryAgentBench** - https://github.com/HUST-AI-HYZ/MemoryAgentBench,
  https://huggingface.co/datasets/ai-hyz/MemoryAgentBench. Its page states it reformulates earlier benchmarks, whose
  terms were not reviewed.

## Models and optional packages used in measurements

Not included here and licensed by their own authors: `Qwen/Qwen3-Embedding-0.6B`, the Groq-hosted chat models named in
the reports, PyTorch, sentence-transformers and numpy.
