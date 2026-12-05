# 3. Character and movement

The asset kit has one survivor body with a skeleton and no animation. Build every player from it. Take the animation from the engine's mannequin animation sets by retargeting them to the survivor's skeleton, or make your own. The [movement and handling notes](reference/pubg/animation_notes.md) and the [reference frames](reference/pubg/keyframes/index.md) show what to aim for.

## The survivor

Give the four seats of a squad four variants of the same body: seat 1 olive, seat 2 slate, seat 3 sand, seat 4 rust. The colour is on the top the survivor wears, so squadmates can tell each other apart across a road. Leave the face uncovered until the player finds a helmet.

The body must hold together. No limb stays in the bind pose, no mesh tears at a joint, and fingers keep their size when the hand closes. Idle, walking, running, crouching, aiming, firing, reloading, being knocked down, sitting in a vehicle and dying each look different from the others.

## Camera

The camera sits behind and above the right shoulder. It stays on the player's side of solid walls. Holding the right mouse button aims: the camera moves in over the shoulder and the field of view narrows as [chapter 5](05_weapons_and_combat.md) describes. Releasing returns to where it was.

## Moving

| Movement | Speed |
| --- | --- |
| Walk (aiming, or Ctrl held) | 2.5 m/s |
| Jog | 4.7 m/s |
| Sprint (Shift) | 6.3 m/s |
| Crouched | 2.0 m/s |
| Knocked down, crawling | 0.6 m/s |

A jump lifts the feet about one metre and carries a running player forward. Under a low obstacle a crouched player stays crouched until there is room to stand.

Watch a runner from the side. The stride lengthens as they speed up, the hips and shoulders turn with each step, and the weight settles over the boot on the ground. That boot stays where it landed until it lifts. On landing from a jump the knees take the weight before the next step. On a slope the boots meet the ground.

## Holding things

A carried gun is held in both hands. Seen from the right, the wrist leads into the rear grip and the index finger reaches the trigger. From behind, the end of the stock rests against the right shoulder and the other hand is farther forward on the gun. Those contacts hold while the survivor stands, steps, crouches, fires and reloads, and they hold from the left side as well as the right. The gun points where the camera aims: looking up or down tilts the arms and the gun with it.

A second gun, when carried, rides on the back. A worn helmet sits on the head and a worn vest on the torso; both move with the body and both are visible to other players.

## What others see

Every player sees every other player in the same stance, with the same gun, doing the same thing, at the same place. A squadmate standing beside you can tell from your character alone when you fire, reload, switch guns, crouch or go down.
