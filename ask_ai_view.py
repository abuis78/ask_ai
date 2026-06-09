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


def display_list_models(provides, all_app_runs, context):
    context["results"] = results = []
    for _summary, action_results in all_app_runs:
        for result in action_results:
            data = result.get_data() or []
            models = [row.get("model") for row in data if row.get("model")]
            provider = ""
            if data:
                provider = data[0].get("provider", "")
            if not provider:
                provider = (result.get_param() or {}).get("model_provider", "")
            results.append({
                "provider": provider,
                "models": models,
                "count": len(models),
                "summary": result.get_summary(),
                "message": result.get_message(),
            })
    return "ask_ai_models.html"
