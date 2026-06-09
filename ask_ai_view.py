# File: ask_ai_view.py
#
# Copyright 2026 Andreas Buis
#
# Custom view for the "ask ai" action. The render path in ask_ai.json
# ("ask_ai_view.display_ask_ai") must match the function name below exactly.


def display_ask_ai(provides, all_app_runs, context):
    context["results"] = results = []
    for _summary, action_results in all_app_runs:
        for result in action_results:
            data = result.get_data()
            if not data:
                continue
            results.append({
                "data": data[0],
                "param": result.get_param(),
                "summary": result.get_summary(),
                "status": result.get_status(),
                "message": result.get_message(),
            })
    return "ask_ai_view.html"
