"""Selected configuration; explicit experiment settings use the research control."""


def selected_settings():
    return {
        "edges": True,
        "stable_branch": 384,
        "feature_rate": 0.0007,
        "bounded": 0.3,
        "contrastive": 0.35,
        "features": 1.5,
        "scores": 0.25,
        "flow_width": 256,
        "variational": True,
        "latent_flow": True,
        "flow_interval": 2,
        "replay": 0.8,
        "competition_top": 3,
        "negative_transfer": 0.3,
    }
