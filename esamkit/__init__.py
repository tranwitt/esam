"""
esamkit: the building blocks of ESAM.

    embedders/, vectorstores/, chunking   documents -> searchable vectors
    baseline, graphstores/, traceability  the vehicle tree, its documents, requirements and tests
    ontology, coverage, health            what must exist, and what is missing
    readers, word_*, diagrams             Word files and pictures -> markdown
    intake, srs, standards                document review, SRS drafting, clause text
    config, environment, factory, llm     settings, profiles, backends, model endpoints

Backends sit behind interfaces, and `factory.py` picks them from the
settings: moving between machines changes environment variables, not code.
"""

__version__ = "0.1.0"
