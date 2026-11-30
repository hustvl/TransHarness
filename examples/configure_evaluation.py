"""Prepare a runner configuration for a released TransHarness policy collection."""

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
COLLECTIONS = {"deepseek": "deepseek-flash-1017", "qwen": "qwen-flash", "glm": "glm-flash"}
SHARED = {"mini-swe": "model_kwargs", "terminus-2": "llm_call_kwargs"}
DEFAULT_EFFORT = {"deepseek": "max", "qwen": "xhigh", "glm": "max"}


def build_config(args):
    collection = ROOT / "policies" / COLLECTIONS[args.family] / args.harness
    if not (collection / "bundle.json").is_file():
        raise ValueError(f"No released collection for {args.family} / {args.harness}")

    template = f"{args.harness}-base" if args.base and args.harness in SHARED else args.harness
    config = json.loads((ROOT / "configs" / "evaluation" / f"{template}.json").read_text(encoding="utf-8"))
    agent = config["agents"][0]
    options = agent["kwargs"]
    if args.endpoint:
        endpoint = urlsplit(args.endpoint)
        if (endpoint.scheme not in {"http", "https"} or not endpoint.hostname
                or endpoint.username is not None or endpoint.password is not None
                or endpoint.query or endpoint.fragment):
            raise ValueError("--endpoint must be a base URL without credentials, query, or fragment")

    if args.harness in SHARED:
        call_key = SHARED[args.harness]
        if args.family != "deepseek":
            if not args.model_id or not args.endpoint:
                raise ValueError("Set --model-id and --endpoint for Qwen or GLM with Mini-SWE or Terminus 2")
            agent["model_name"] = f"openai/{args.model_id}"
            options[call_key] = {"api_base": args.endpoint}
        else:
            if args.model_id:
                agent["model_name"] = f"deepseek/{args.model_id}"
            if args.endpoint:
                options[call_key]["api_base"] = args.endpoint
        call_options = options[call_key]
        call_options.get("extra_body", call_options)["reasoning_effort"] = (
            args.reasoning_effort or DEFAULT_EFFORT[args.family]
        )
    elif args.harness == "qwen-code":
        if not all((args.model_id, args.endpoint, args.runtime)):
            raise ValueError("Qwen Code requires --model-id, --endpoint, and --runtime")
        if args.reasoning_effort:
            raise ValueError("Set Qwen Code provider options in its CLI settings")
        agent["model_name"] = args.model_id
        options["endpoint"] = args.endpoint
        options["cli_settings"] = str(ROOT / "configs" / "qwen-code-settings.json")
        config["native"]["runtime"] = str(args.runtime.resolve(strict=True))
    else:
        if not args.checkout:
            raise ValueError(f"{args.harness} requires --checkout")
        checkout = args.checkout.resolve(strict=True)
        config["native"].update(checkout=str(checkout), node=args.node)
        if args.harness == "deepseek-harness":
            if not args.sdk:
                raise ValueError("DeepSeek Harness requires --sdk")
            config["native"]["sdk"] = str(args.sdk.resolve(strict=True))
        else:
            provider = args.builtin_provider_file or (
                checkout / "apps/zcode-cli/packages/cli/dist/provider/zcode-builtin.json"
            )
            config["native"]["builtin_provider_file"] = str(provider.resolve(strict=True))
        if args.model_id:
            agent["model_name"] = args.model_id
        if args.endpoint:
            options["base_url"] = args.endpoint
        if args.reasoning_effort:
            options["reasoning_effort"] = args.reasoning_effort
    return config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", choices=COLLECTIONS, required=True)
    parser.add_argument("--harness", choices=(*SHARED, "qwen-code", "deepseek-harness", "zcode"), required=True)
    parser.add_argument("--output", type=Path, required=True, help="New runner configuration file")
    parser.add_argument("--base", action="store_true", help="Prepare the base harness configuration")
    parser.add_argument("--model-id", help="Provider model ID without a LiteLLM provider prefix")
    parser.add_argument("--endpoint", help="Provider API base URL")
    parser.add_argument("--reasoning-effort", help="Set an explicit provider-supported reasoning effort")
    parser.add_argument("--runtime", type=Path, help="Qwen Code runtime directory")
    parser.add_argument("--checkout", type=Path, help="Built DeepSeek Harness or ZCode checkout")
    parser.add_argument("--sdk", type=Path, help="DeepSeek Harness Python SDK directory")
    parser.add_argument("--node", default="node", help="Linux Node executable for DeepSeek Harness or ZCode")
    parser.add_argument("--builtin-provider-file", type=Path, help="ZCode bundled provider configuration")
    args = parser.parse_args()
    try:
        config = build_config(args)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as output:
            json.dump(config, output, indent=2)
            output.write("\n")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
