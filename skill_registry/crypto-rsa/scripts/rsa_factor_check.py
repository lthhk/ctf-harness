"""Small RSA factor check helper. Reusable deterministic script in Skill dir."""
import sys
import sympy


def check(n: int) -> dict:
    factors = sympy.factorint(n)
    return {"n": n, "factors": factors, "factorable": len(factors) > 1}


if __name__ == "__main__":
    n = int(sys.argv[1])
    print(check(n))
