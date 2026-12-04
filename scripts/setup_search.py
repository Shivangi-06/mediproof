"""Create the Vertex AI Search app that the investigator and voice agents search for intel.

Usage (Cloud Shell):  python3 scripts/setup_search.py <PROJECT_ID>
Creates data store `mediproof-intel` (structured, no content), imports the intel documents
(known fake variants, regulator alerts, export-only lots, product profiles) and an engine
`mediproof-intel-engine`. Prints the env var to pass to Cloud Run: VERTEX_SEARCH_ENGINE=mediproof-intel-engine
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from google.api_core.exceptions import AlreadyExists  # noqa: E402
from google.cloud import discoveryengine_v1 as de  # noqa: E402
from google.protobuf import struct_pb2  # noqa: E402

from app.search import intel_documents  # noqa: E402

DATA_STORE = "mediproof-intel"
ENGINE = "mediproof-intel-engine"


def main(project: str):
    parent = f"projects/{project}/locations/global/collections/default_collection"
    ds_client = de.DataStoreServiceClient()
    try:
        op = ds_client.create_data_store(request=de.CreateDataStoreRequest(
            parent=parent, data_store_id=DATA_STORE,
            data_store=de.DataStore(display_name="MediProof intel", industry_vertical=de.IndustryVertical.GENERIC,
                                    solution_types=[de.SolutionType.SOLUTION_TYPE_SEARCH],
                                    content_config=de.DataStore.ContentConfig.NO_CONTENT)))
        op.result(timeout=300)
        print("data store created")
    except AlreadyExists:
        print("data store exists")

    docs = []
    for d in intel_documents():
        s = struct_pb2.Struct()
        s.update({k: v for k, v in d.items() if k != "id"})
        docs.append(de.Document(id=d["id"], struct_data=s))
    doc_client = de.DocumentServiceClient()
    op = doc_client.import_documents(request=de.ImportDocumentsRequest(
        parent=f"{parent}/dataStores/{DATA_STORE}/branches/default_branch",
        inline_source=de.ImportDocumentsRequest.InlineSource(documents=docs),
        reconciliation_mode=de.ImportDocumentsRequest.ReconciliationMode.FULL))
    res = op.result(timeout=600)
    print(f"imported {len(docs)} documents; errors: {list(res.error_samples)[:3]}")

    eng_client = de.EngineServiceClient()
    try:
        op = eng_client.create_engine(request=de.CreateEngineRequest(
            parent=parent, engine_id=ENGINE,
            engine=de.Engine(display_name="MediProof intel search", data_store_ids=[DATA_STORE],
                             solution_type=de.SolutionType.SOLUTION_TYPE_SEARCH,
                             search_engine_config=de.Engine.SearchEngineConfig(
                                 search_tier=de.SearchTier.SEARCH_TIER_STANDARD))))
        op.result(timeout=300)
        print("engine created")
    except AlreadyExists:
        print("engine exists")
    print(f"VERTEX_SEARCH_ENGINE={ENGINE}")


if __name__ == "__main__":
    main(sys.argv[1])
