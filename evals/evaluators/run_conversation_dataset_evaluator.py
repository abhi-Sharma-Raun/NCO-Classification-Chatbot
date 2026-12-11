import asyncio
from pathlib import Path
from .conversation_dataset_evaluator import build_judge_input, GraphAdapter, load_jsonl_dataset, ConversationResultWriter
from .Judges.conversation_dataset_judge import ConversationJudge

import sys
from pathlib import Path
project_root = Path(__file__).resolve().parent.parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))
from app.config import settings



async def run_conversation(record: dict, graph_adapter: GraphAdapter) -> dict:
    state = {}
    executed_turns = []
    raw_outputs = []
    for user_turn in record["conversation"]:
        state, response, raw_output = await graph_adapter.invoke_user_turn(previous_state=state, user_text=user_turn["content"])
        executed_turns.append({
            "turn_id": user_turn["turn"],
            "assistant_response": response["assistant_response"],
            "assistant_status": response["assistant_status"],
        })
        raw_outputs.append(raw_output)
    return {
        "conversation_id": record["id"],
        "executed_turns": executed_turns,
        "final_state": state,
        "raw_outputs": raw_outputs,
    }


async def main():
    from .eval_graph import build_evaluation_graph
    curr_dir = Path(__file__).resolve().parent
    conversation_dataset_path = curr_dir.parent / "datasets" / "conversational_eval_dataset.jsonl"
    dataset = load_jsonl_dataset(conversation_dataset_path)
    output_dir = curr_dir.parent / "results"
    res_file_path = output_dir / "conversation_eval_traces.jsonl"
    with res_file_path.open("r", encoding="utf-8") as file:          #TOKEN CONSTRAINTS: It is just so that i do not have to run already succeded evals again bsc of token constraints
        num_exmps_done = sum(1 for _ in file)
    dataset = dataset[num_exmps_done::]
    
    eval_graph = build_evaluation_graph(api_key=settings.groq_eval_api_key)
    graph_adapter = GraphAdapter(eval_graph)
    conv_judge = ConversationJudge(api_key = settings.groq_eval_api_key)
    
    writer = ConversationResultWriter(output_dir=output_dir, dataset_version="1.0")
    
    for record in dataset:
        result = await run_conversation(record=record, graph_adapter=graph_adapter)
        judge_input = build_judge_input(record=record, executed_turns=result["executed_turns"])
        judge_output = conv_judge.evaluate(judge_input)
        evaluation = {
            "judge_output": judge_output["judge_output"],
            "metrics": judge_output["metrics"],
            "raw_output": judge_output["raw_output"],
        }
        execution = {
            "executed_turns": result["executed_turns"],
            "final_state": result["final_state"],
            "raw_outputs": result["raw_outputs"],
        }
        writer.save_conversation(conversation_id=record["id"], execution=execution, evaluation=evaluation)
        print(f"done record: {record["id"]}")

if __name__ == "__main__":
    asyncio.run(main())