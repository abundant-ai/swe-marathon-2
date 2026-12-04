"""Import the reference game's editable outdoor scenery and the player's weighted character mesh."""

from __future__ import annotations

from pathlib import Path

import unreal

ART = Path(__file__).resolve().parents[1] / "Art"
ASSETS = "/Game/RidgeArt"
MATERIALS = "/Game/BRMaterials"


def import_art_file(
    path: Path, options: unreal.FbxImportUI | None = None
) -> unreal.Object:
    """Import one supplied texture or mesh, retaining a stable asset name across builds.

    Args:
        path: Original file distributed with the editable reference project.
        options: Explicit legacy FBX settings for skeletal and static meshes.

    Returns:
        The imported Unreal asset.

    Raises:
        RuntimeError: The editor did not create the requested asset.
    """
    target = f"{ASSETS}/{path.stem}"
    if unreal.EditorAssetLibrary.does_asset_exist(target):
        return unreal.EditorAssetLibrary.load_asset(target)
    task = unreal.AssetImportTask()
    for key, value in {
        "filename": str(path),
        "destination_path": ASSETS,
        "destination_name": path.stem,
        "automated": True,
        "save": True,
    }.items():
        task.set_editor_property(key, value)
    if options is not None:
        task.set_editor_property("options", options)
        task.set_editor_property("factory", unreal.FbxFactory())
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    asset = unreal.EditorAssetLibrary.load_asset(target)
    if asset is None:
        raise RuntimeError(
            f"Unreal did not import {path.name}: {task.imported_object_paths}"
        )
    return asset


def surface(
    name: str,
    texture: unreal.Texture2D | None = None,
    *,
    skeletal: bool = False,
    leaves: bool = False,
    tile_cm: float = 0,
    normal: unreal.Texture2D | None = None,
    roughness: unreal.Texture2D | None = None,
    opacity_mask: unreal.Texture2D | None = None,
    meadow: unreal.Texture2D | None = None,
    repeat: float = 1.0,
) -> unreal.Material:
    """Create a lit surface with a small ambient contribution for shaded players and trees.

    Args:
        name: Material asset name.
        texture: Optional diffuse photograph or foliage atlas.
        skeletal: Enable the character shader and preserve the clothing colours in shade.
        leaves: Use the texture's alpha channel to cut out the leaf silhouettes.
        tile_cm: Width of a repeat in world centimetres for terrain.
        normal: Optional tangent-space surface detail in Unreal's normal-map convention.
        opacity_mask: Optional coverage map for fine hair around the face.
        roughness: Optional scalar roughness for the character's cloth, gear and skin.
        meadow: Photograph of a broader patch of grass and rock for the landscape.
        repeat: Number of UV tiles across a native mesh face.

    Returns:
        The saved material, ready for the Linux cook.
    """
    path = f"{MATERIALS}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        return unreal.EditorAssetLibrary.load_asset(path)
    mat = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
        name, MATERIALS, unreal.Material, unreal.MaterialFactoryNew()
    )
    edit = unreal.MaterialEditingLibrary
    if texture:
        colour_type = (
            unreal.MaterialExpressionTextureSampleParameter2D
            if skeletal
            else unreal.MaterialExpressionTextureSample
        )
        colour = edit.create_material_expression(mat, colour_type, -410, 0)
        colour.set_editor_property("texture", texture)
        if skeletal:
            colour.set_editor_property("parameter_name", "UniformCloth")
        if repeat != 1.0:
            coords = edit.create_material_expression(
                mat, unreal.MaterialExpressionTextureCoordinate, -680, 0
            )
            scale = edit.create_material_expression(
                mat, unreal.MaterialExpressionMultiply, -530, 0
            )
            scale.set_editor_property("const_b", repeat)
            edit.connect_material_expressions(coords, "", scale, "A")
            edit.connect_material_expressions(scale, "", colour, "UVs")
        if tile_cm:
            world = edit.create_material_expression(
                mat, unreal.MaterialExpressionWorldPosition, -1050, 0
            )
            xy = edit.create_material_expression(
                mat, unreal.MaterialExpressionComponentMask, -860, 0
            )
            for ch in ("r", "g", "b", "a"):
                xy.set_editor_property(ch, ch in ("r", "g"))
            scale = edit.create_material_expression(
                mat, unreal.MaterialExpressionMultiply, -650, 0
            )
            scale.set_editor_property("const_b", 1 / tile_cm)
            edit.connect_material_expressions(world, "", xy, "")
            edit.connect_material_expressions(xy, "", scale, "A")
            if not any(
                edit.connect_material_expressions(scale, "", colour, pin)
                for pin in ("UVs", "Coordinates", "")
            ):
                raise RuntimeError(
                    f"Could not connect the ground texture coordinates for {name}"
                )
    else:
        colour = edit.create_material_expression(
            mat, unreal.MaterialExpressionVectorParameter, -410, 0
        )
        colour.set_editor_property("parameter_name", "Color")
        colour.set_editor_property(
            "default_value", unreal.LinearColor(0.5, 0.5, 0.5, 1)
        )
    if name == "M_EveningSky":
        mat.set_editor_property("two_sided", True)
        mat.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
        mat.set_editor_property("is_sky", True)
        edit.connect_material_property(
            colour, "RGB", unreal.MaterialProperty.MP_EMISSIVE_COLOR
        )
        edit.recompile_material(mat)
        unreal.EditorAssetLibrary.save_asset(path, False)
        return mat
    if skeletal:
        mat.set_editor_property("used_with_skeletal_mesh", True)
    else:
        mat.set_editor_property("used_with_instanced_static_meshes", True)
    pigment = colour
    channel = "RGB" if texture else ""
    if name == "M_Field":
        broad = edit.create_material_expression(
            mat, unreal.MaterialExpressionTextureSample, -410, -420
        )
        broad.set_editor_property("texture", meadow)
        large_uv = edit.create_material_expression(
            mat, unreal.MaterialExpressionTextureCoordinate, -650, -420
        )
        # Each terrain UV covers 3.5 metres. A rocky meadow spans about 46 metres.
        large_uv.set_editor_property("u_tiling", 0.076)
        large_uv.set_editor_property("v_tiling", 0.076)
        edit.connect_material_expressions(large_uv, "", broad, "UVs")
        ground = edit.create_material_expression(
            mat, unreal.MaterialExpressionLinearInterpolate, -285, -340
        )
        ground.set_editor_property("const_alpha", 0.69)
        edit.connect_material_expressions(colour, "RGB", ground, "A")
        edit.connect_material_expressions(broad, "RGB", ground, "B")
        ground_tint = edit.create_material_expression(
            mat, unreal.MaterialExpressionVertexColor, -470, -230
        )
        pigment = edit.create_material_expression(
            mat, unreal.MaterialExpressionMultiply, -190, -80
        )
        edit.connect_material_expressions(ground, "", pigment, "A")
        edit.connect_material_expressions(ground_tint, "RGB", pigment, "B")
        channel = ""
    edit.connect_material_property(
        pigment, channel, unreal.MaterialProperty.MP_BASE_COLOR
    )
    fill = edit.create_material_expression(
        mat, unreal.MaterialExpressionMultiply, -140, 110
    )
    fill.set_editor_property(
        "const_b", 0.025 if skeletal else 0.10 if leaves else 0.035
    )
    edit.connect_material_expressions(pigment, channel, fill, "A")
    edit.connect_material_property(fill, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    if normal is not None:
        normal.set_editor_property(
            "compression_settings", unreal.TextureCompressionSettings.TC_NORMALMAP
        )
        normal.set_editor_property("srgb", False)
        unreal.EditorAssetLibrary.save_loaded_asset(normal, False)
        relief = edit.create_material_expression(
            mat, unreal.MaterialExpressionTextureSample, -420, 340
        )
        relief.set_editor_property("texture", normal)
        relief.set_editor_property(
            "sampler_type", unreal.MaterialSamplerType.SAMPLERTYPE_NORMAL
        )
        edit.connect_material_property(relief, "RGB", unreal.MaterialProperty.MP_NORMAL)
    if roughness is not None:
        roughness.set_editor_property("srgb", False)
        unreal.EditorAssetLibrary.save_loaded_asset(roughness, False)
        rough = edit.create_material_expression(
            mat, unreal.MaterialExpressionTextureSample, -420, 500
        )
        rough.set_editor_property("texture", roughness)
        rough.set_editor_property(
            "sampler_type", unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_COLOR
        )
        edit.connect_material_property(rough, "R", unreal.MaterialProperty.MP_ROUGHNESS)
    else:
        rough = edit.create_material_expression(
            mat, unreal.MaterialExpressionConstant, -150, 250
        )
        rough.set_editor_property("r", 0.58 if name == "M_Equipment" else 0.86)
        edit.connect_material_property(rough, "", unreal.MaterialProperty.MP_ROUGHNESS)
    if name == "M_VergeGrass":
        mat.set_editor_property("two_sided", True)
    if opacity_mask:
        mask = edit.create_material_expression(
            mat, unreal.MaterialExpressionTextureSample, -420, 620
        )
        mask.set_editor_property("texture", opacity_mask)
        mat.set_editor_property("blend_mode", unreal.BlendMode.BLEND_MASKED)
        mat.set_editor_property("two_sided", True)
        edit.connect_material_property(
            mask, "R", unreal.MaterialProperty.MP_OPACITY_MASK
        )
    if leaves:
        mat.set_editor_property("blend_mode", unreal.BlendMode.BLEND_MASKED)
        mat.set_editor_property("two_sided", True)
        edit.connect_material_property(
            colour, "A", unreal.MaterialProperty.MP_OPACITY_MASK
        )
    edit.recompile_material(mat)
    unreal.EditorAssetLibrary.save_asset(path, False)
    return mat


def impact_material(name: str, texture: unreal.Texture2D, *, decal: bool) -> None:
    """Cook the short green spray or the persistent mark on the moving fabric.

    Args:
        name: Destination material in the cooked game.
        texture: Original RGBA artwork.
        decal: Project a puncture on fabric or light the transient spray.
    """
    path = f"{MATERIALS}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        return
    material = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
        name, MATERIALS, unreal.Material, unreal.MaterialFactoryNew()
    )
    if decal:
        material.set_editor_property(
            "material_domain", unreal.MaterialDomain.MD_DEFERRED_DECAL
        )
    else:
        material.set_editor_property("two_sided", True)
        material.set_editor_property(
            "shading_model", unreal.MaterialShadingModel.MSM_UNLIT
        )
    material.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)
    edit = unreal.MaterialEditingLibrary
    sample = edit.create_material_expression(
        material, unreal.MaterialExpressionTextureSample, -240, 0
    )
    sample.set_editor_property("texture", texture)
    output = (
        unreal.MaterialProperty.MP_BASE_COLOR
        if decal
        else unreal.MaterialProperty.MP_EMISSIVE_COLOR
    )
    edit.connect_material_property(sample, "RGB", output)
    if decal:
        edit.connect_material_property(sample, "A", unreal.MaterialProperty.MP_OPACITY)
    else:
        fade = edit.create_material_expression(
            material, unreal.MaterialExpressionScalarParameter, -300, 180
        )
        fade.set_editor_property("parameter_name", "Opacity")
        fade.set_editor_property("default_value", 1.0)
        mixed = edit.create_material_expression(
            material, unreal.MaterialExpressionMultiply, -90, 120
        )
        edit.connect_material_expressions(sample, "A", mixed, "A")
        edit.connect_material_expressions(fade, "", mixed, "B")
        edit.connect_material_property(mixed, "", unreal.MaterialProperty.MP_OPACITY)
    edit.recompile_material(material)
    unreal.EditorAssetLibrary.save_loaded_asset(material, False)


def character_dependencies(
    mesh: unreal.SkeletalMesh, *, body: bool
) -> list[unreal.Object]:
    """Return packages needed by the full survivor or the first-person sleeves.

    Args:
        mesh: Character mesh that has finished importing.
        body: True for the complete third-person body. The sleeves are visual only.

    Returns:
        Skeleton and mesh, plus the full body's physics asset.

    Raises:
        RuntimeError: A required package is absent.
    """
    if mesh.skeleton is None:
        raise RuntimeError(f"Character mesh has no skeleton: {mesh.get_name()}")
    if body and mesh.physics_asset is None:
        raise RuntimeError(f"Full character has no physics asset: {mesh.get_name()}")
    packages = [mesh.skeleton, mesh]
    if body:
        packages.append(mesh.physics_asset)
    return packages


def create_ridge_art() -> None:
    """Import the four survivors with a shared skeleton, their clothing, scenery and props."""
    textures = {
        path.stem: import_art_file(path)
        for path in sorted(ART.iterdir())
        if path.suffix in {".jpg", ".png"}
    }
    surface("M_RidgePaint")
    impact_material("M_ClothPuncture", textures["ClothPuncture"], decal=True)
    impact_material("M_GreenSpray", textures["GreenSpray"], decal=False)
    impact_material("M_ShotPulse", textures["ShotPulse"], decal=False)
    surface(
        "M_ScoutFabric",
        textures["ScoutCloth"],
        skeletal=True,
        normal=textures["ScoutNormal"],
        roughness=textures["ScoutRough"],
        opacity_mask=textures["ScoutOpacity"],
    )
    outfits = ("Slate", "Sage", "Clay")
    for outfit in outfits:
        surface(
            "M_" + outfit + "Fabric",
            textures["Cloth" + outfit],
            skeletal=True,
            normal=textures[outfit + "Normal"],
            roughness=textures[outfit + "Rough"],
            opacity_mask=textures[outfit + "Opacity"],
        )
    surface(
        "M_Field", textures["GrassField"], tile_cm=350, meadow=textures["HillMeadow"]
    )
    surface("M_Road", textures["RoadSurface"], tile_cm=1900)
    surface("M_EveningSky", textures["EveningSky"])
    for name, repeats in (
        ("FarmPlaster", 2.0),
        ("FarmBrick", 3.0),
        ("ClayRoof", 3.0),
        ("RidgeRock", 1.0),
    ):
        surface("M_" + name, textures[name], repeat=repeats)
    verge = surface("M_VergeGrass", textures["VergeGrass"])
    equipment = surface("M_Equipment", textures["EquipmentFinish"])
    m16 = surface("M_M16Finish", textures["M16Finish"], normal=textures["M16Normal"])
    rpg = surface("M_RPGFinish", textures["RPGFinish"])
    props = ("LootAK", "LootM16", "LootSCAR", "LootRPG")
    helmets = ("HelmetI", "HelmetII", "HelmetIII")
    vests = ("VestI", "VestII", "VestIII")
    vest_fabric = surface("M_VestFabric", textures["VestFabric"])
    finishes = {
        name[4:]: surface("M_" + name, tex)
        for name, tex in textures.items()
        if name.startswith("Gear")
    }
    body_skeleton = None
    dinner_finishes = {
        "SeasonedOak": surface(
            "M_FeastOak",
            textures["FeastWood"],
            normal=textures["FeastWoodNormal"],
            roughness=textures["FeastWoodRough"],
        ),
        "TableEnamel": surface("M_TableEnamel", textures["TableEnamel"]),
        "GreenRim": finishes["Enamel"],
        "BrownedSkin": surface("M_PortionSkin", textures["PortionSkin"]),
        "FoodBone": surface("M_FoodBone", textures["FoodBone"]),
    }
    roast = surface(
        "M_Roast",
        textures["RoastColour"],
        normal=textures["RoastNormal"],
        roughness=textures["RoastRough"],
    )
    survivors = (
        "RidgeScout",
        "ScoutArms",
        "RidgeDiner",
        *(part + outfit for outfit in outfits for part in ("Scout", "Arms", "Diner")),
    )
    for model in (
        *survivors,
        "Birches",
        "Maples",
        "VergeTuft",
        *props,
        *helmets,
        *vests,
        "DinnerRoast",
        "ChickenPortion",
        "DinnerFurniture",
    ):
        skeletal = model in survivors
        opts = unreal.FbxImportUI()
        opts.set_editor_property("automated_import_should_detect_type", False)
        opts.set_editor_property(
            "mesh_type_to_import",
            unreal.FBXImportType.FBXIT_SKELETAL_MESH
            if skeletal
            else unreal.FBXImportType.FBXIT_STATIC_MESH,
        )
        opts.set_editor_property("import_as_skeletal", skeletal)
        opts.set_editor_property("import_mesh", True)
        opts.set_editor_property("import_animations", False)
        opts.set_editor_property("import_materials", False)
        opts.set_editor_property("import_textures", False)
        if skeletal:
            opts.set_editor_property("create_physics_asset", model == "RidgeScout")
            if model != "RidgeScout":
                opts.set_editor_property("skeleton", body_skeleton)
            opts.skeletal_mesh_import_data.set_editor_property(
                "vertex_color_import_option", unreal.VertexColorImportOption.REPLACE
            )
        else:
            opts.static_mesh_import_data.set_editor_property("combine_meshes", True)
            opts.static_mesh_import_data.set_editor_property(
                "auto_generate_collision", False
            )
        asset = import_art_file(ART / (model + ".fbx"), opts)
        if skeletal:
            if not isinstance(asset, unreal.SkeletalMesh):
                raise RuntimeError(
                    "The reference scout must import with its weighted skeleton"
                )
            dependencies = character_dependencies(asset, body=model == "RidgeScout")
            if model == "RidgeScout":
                body_skeleton = asset.skeleton
            if not unreal.EditorAssetLibrary.save_loaded_assets(dependencies, False):
                raise RuntimeError(
                    "Could not save all scout asset packages for the Linux cook"
                )
            content = ART.parent / "Content"
            for item in dependencies:
                package = item.get_path_name().split(".", 1)[0]
                saved = content / (package.removeprefix("/Game/") + ".uasset")
                if not saved.is_file():
                    raise RuntimeError(
                        f"The imported character dependency was not saved: {package}"
                    )
            continue
        for i, slot in enumerate(asset.get_editor_property("static_materials")):
            if model in {"DinnerFurniture", "ChickenPortion", "DinnerRoast"}:
                slot_name = str(slot.get_editor_property("material_slot_name")).split(
                    "."
                )[0]
                asset.set_material(
                    i, roast if model == "DinnerRoast" else dinner_finishes[slot_name]
                )
                continue
            if model in helmets:
                finish = str(slot.get_editor_property("material_slot_name")).split(".")[
                    0
                ]
                asset.set_material(i, finishes[finish])
                continue
            if model in vests:
                asset.set_material(i, vest_fabric)
                continue
            if model in props or model == "VergeTuft":
                asset.set_material(
                    i,
                    {"VergeTuft": verge, "LootM16": m16, "LootRPG": rpg}.get(
                        model, equipment
                    ),
                )
                continue
            name = str(slot.get_editor_property("material_slot_name"))
            part = "Leaves" if "leav" in name.lower() else "Bark"
            material = surface(
                "M_" + model + part, textures[model + part], leaves=part == "Leaves"
            )
            asset.set_material(i, material)
        unreal.EditorAssetLibrary.save_loaded_asset(asset, False)
