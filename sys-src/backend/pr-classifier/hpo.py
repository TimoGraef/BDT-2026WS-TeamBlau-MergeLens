"""Sequential Phase-2 proposals followed by synchronous, best-so-far halving."""
import json
import shutil
import tempfile
from pathlib import Path

import optuna
import torch
from safetensors.torch import save_file
from torch.utils.data import DataLoader

from pr_classifier import FusionClassifier


BASELINE = {"learning_rate": 1e-3, "batch_size": 8, "weight_decay": 0.01, "dropout": 0.2}
SEARCH_SPACE = {
    "learning_rate": optuna.distributions.FloatDistribution(1e-4, 3e-3, log=True),
    "batch_size": optuna.distributions.CategoricalDistribution([4, 8, 16]),
    "weight_decay": optuna.distributions.FloatDistribution(1e-5, 1e-1, log=True),
    "dropout": optuna.distributions.FloatDistribution(0.0, 0.5),
}


def score(entry):
    metrics = entry["validation"]
    return metrics["accuracy"], -metrics["loss"], -entry["epoch"]


def best_entry(config):
    return config["history"][config["best_epoch"] - 1]


def trial_summary(config):
    best = best_entry(config)["validation"]
    history = [
        {"epoch": entry["epoch"], "train_loss": entry["train"]["loss"],
         "validation_accuracy": entry["validation"]["accuracy"], "validation_loss": entry["validation"]["loss"]}
        for entry in config["history"]
    ]
    return {**config, "best_accuracy": best["accuracy"], "best_loss": best["loss"], "history": history}


def advance(config, directory, text_model, training, validation, device, seed, run_epoch, target_epoch):
    """Resume the latest optimizer step, keeping the best validation weights separately."""
    params = config["params"]
    torch.manual_seed(seed)
    head = FusionClassifier(text_model, dropout=params["dropout"]).head.to(device)
    optimizer = torch.optim.AdamW(head.parameters(), lr=params["learning_rate"], weight_decay=params["weight_decay"])
    generator = torch.Generator().manual_seed(seed)
    batches = DataLoader(training, batch_size=params["batch_size"], shuffle=True, generator=generator)
    last = directory / "last.pt"
    if config["history"]:
        state = torch.load(last, map_location="cpu", weights_only=True)
        head.load_state_dict(state["head"])
        optimizer.load_state_dict(state["optimizer"])
        generator.set_state(state["shuffle"])
        torch.set_rng_state(state["cpu_rng"])
        if device.type == "cuda":
            torch.cuda.set_rng_state(state["cuda_rng"], device)
    else:
        directory.mkdir()

    for epoch in range(len(config["history"]) + 1, target_epoch + 1):
        entry = {"epoch": epoch, "train": run_epoch(head, batches, device, optimizer),
                 "validation": run_epoch(head, validation, device)}
        config["history"].append(entry)
        if epoch == 1 or score(entry) > score(best_entry(config)):
            config["best_epoch"] = epoch
            save_file(head.state_dict(), directory / "best.safetensors")
        print(f"{config['id']} epoch {epoch}: val accuracy {entry['validation']['accuracy']:.4f}, "
              f"best epoch {config['best_epoch']}")

    torch.save({
        "epoch": target_epoch, "head": head.state_dict(), "optimizer": optimizer.state_dict(),
        "shuffle": generator.get_state(), "cpu_rng": torch.get_rng_state(),
        "cuda_rng": torch.cuda.get_rng_state(device) if device.type == "cuda" else None,
    }, last)


def search(model, training, validation, output, device, trials, seed, run_epoch):
    startup = min(10, max(1, trials // 3))
    sampler = optuna.samplers.TPESampler(seed=seed, n_startup_trials=startup)
    study = optuna.create_study(direction="maximize", sampler=sampler)
    study.enqueue_trial(BASELINE)
    validation_batches = DataLoader(validation, batch_size=8)
    configs, rounds = [], []
    with tempfile.TemporaryDirectory(prefix="hpo-") as work:
        root = Path(work)
        epoch = 3
        for number in range(1, trials + 1):
            trial = study.ask(fixed_distributions=SEARCH_SPACE)
            config = {"id": f"c{number:03d}", "params": trial.params, "history": []}
            print(f"{config['id']}: {trial.params}")
            advance(config, root / config["id"], model.text_model, training, validation_batches,
                    device, seed, run_epoch, epoch)
            config["tpe_score"] = best_entry(config)["validation"]["accuracy"]
            study.tell(trial, config["tpe_score"])
            configs.append(config)

        active = configs.copy()
        while True:
            active.sort(key=lambda c: score(best_entry(c)), reverse=True)
            keep = max(1, len(active) // 2)
            ranking = [c["id"] for c in active]
            rounds.append({"epoch": epoch, "ranking": ranking, "survivors": ranking[:keep]})
            print(f"Epoch {epoch}: keeping {keep}/{len(active)}: {', '.join(ranking[:keep])}")
            for config in active[keep:]:
                config["eliminated_after"] = epoch
                shutil.rmtree(root / config["id"])
            active = active[:keep]
            if keep == 1:
                break
            epoch += 1
            for config in active:
                advance(config, root / config["id"], model.text_model, training, validation_batches,
                        device, seed, run_epoch, epoch)

        winner = active[0]
        shutil.copyfile(root / winner["id"] / "best.safetensors", output / "fusion.safetensors")

    summary = {
        "sampler": "TPESampler", "optuna_version": optuna.__version__, "seed": seed,
        "startup_trials": startup, "trials": trials, "initial_epochs": 3,
        "search_space": {name: json.loads(optuna.distributions.distribution_to_json(distribution))
                         for name, distribution in SEARCH_SPACE.items()},
        "winner": winner["id"],
        "rounds": rounds, "configs": [trial_summary(config) for config in configs],
    }
    return winner, summary
