"""Simple CLI tool — needs --format flag added."""
import argparse
import json


DATA = [
    {"name": "Alice", "score": 95},
    {"name": "Bob", "score": 82},
    {"name": "Charlie", "score": 91},
]


def main():
    parser = argparse.ArgumentParser(description="Show scores")
    parser.add_argument("--sort", action="store_true", help="Sort by score")
    # TODO: add --format flag with choices: "table", "json", "csv"
    # Default should be "table"

    args = parser.parse_args()

    data = DATA
    if args.sort:
        data = sorted(data, key=lambda x: x["score"], reverse=True)

    # TODO: format output based on --format flag
    # For now, always prints table
    print(f"{'Name':<12} {'Score':<6}")
    print("-" * 18)
    for item in data:
        print(f"{item['name']:<12} {item['score']:<6}")


if __name__ == "__main__":
    main()
