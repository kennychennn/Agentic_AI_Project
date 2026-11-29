from pathlib import Path
from src.data.loader import load_scenario
from src.scheduling.engine import build_schedules
from src.ai.explainer import explain
from src.ui.cli import show_schedule


def main():
    project_root = Path(__file__).resolve().parent
    orders, settings = load_scenario(project_root / "data" / "scenario.json")
    baseline, proposed = build_schedules(orders, settings)
    print(settings["scenario_name"])
    show_schedule(baseline)
    show_schedule(proposed)
    print("\nAI 排程說明（目前為模板示範，尚未連接語言模型）")
    print(explain(baseline, proposed))
    print("\n注意：排程結果僅供模擬比較，需由現場人員確認。")

if __name__ == "__main__":
    main()
