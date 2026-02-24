import requests

from config import API_KEY, BASE_URL


def check_einfra_connectivity():
    response = requests.get(
        f"{BASE_URL}/models", headers={"Authorization": f"Bearer {API_KEY}"}
    )

    if response.status_code != 200:
        raise RuntimeError(
            f"Connectivity check failed: {response.status_code} {response.text}"
        )

    data = response.json()
    models = [m["id"] for m in data.get("data", [])]

    print(f"[E-INFRA]: {len(models)} models available")
    for m in models[:10]:
        print("  -", m)

    return models


if __name__ == "__main__":
    models = check_einfra_connectivity()
    print("\nFirst model:", models[0] if models else "NONE")
