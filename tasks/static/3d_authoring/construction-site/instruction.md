Our illustrator needs one editable Blender site for a construction spread and a short film showing how a temporary footbridge is installed. You have up to eight hours for the whole job. The site photographs and bridge detail sheets are in `/app/references/`. Work at full scale so we can move the camera in close, scrub the lift and order a wider version from the same file.

Make it a stand-alone plot about 48 m wide and 36 m deep, with the edge of the terrain ending at the site boundary. Use metres, with Z up, the centre of the plot at the origin, and undisturbed ground at Z = 0. The access side faces −Y. Looking in from there, put the tracked digger at the front left beside a cut in the earth and the dump truck on the haul road at the front right. The concrete mixer is farther back on the left. On the right, a mobile crane truck is lifting a beam beside the partly built concrete frame. For the matching close-ups, keep the centres of the four machines near their positions in the plan. In metres from the site centre, the digger sits around (−12, −7), the dump truck (10, −8), the mixer (−13, 8) and the crane (12, 6).

At close range I want to see how each machine is put together. Give the digger two crawler tracks, a glazed cab, a jointed boom and stick, hydraulic cylinders and a toothed bucket that can reach the excavation. The dump truck needs a cab, wheels and an open tipping body with a tailgate. On the crane I want to see the extended outriggers taking its weight, the sections of the raised boom and the cable, hook and sling carrying the beam. Give the mixer its inclined drum, rear hopper and discharge chute. Keep these assemblies editable in the Blender file so our illustrator can adjust a part for a close-up.

Build the site around the work. Give the excavation a bottom and exposed cut faces below grade, pile the excavated soil nearby, and carry a gravel haul road past the equipment. Show the concrete slab, columns, beams, unfinished deck, formwork and exposed reinforcing bars. Place at least six human-scale workers in hard hats and high-visibility clothing. Give them different jobs and poses that read from the nearby equipment and materials. Use the references for the arrangement, finish and daylight, including the differences between bare soil, gravel, concrete, timber and steel.

Leave the opening arrangement on frame 1. On frame 81 show the digger’s bucket curled in and lifted clear of the cut, the dump body tipped about its rear hinge, the crane’s hook, sling and level beam raised together, and the mixer’s discharge chute swung aside. Keep the vehicles parked and the crew and building in place for these matched stills.

## The footbridge

Cut to the same site later that day on frame 101. The steel lift is finished. The mobile crane will now carry a six-metre pedestrian span from timber trestles to a separate service cut. Look along the bridge from either bank and you should see daylight through both side trusses. Give each side four open braced bays, low end posts and a raised middle chord with sloping shoulders. At close range show the gusset plates, bolt heads, toe boards, four inboard lifting eyes and the individual bars and openings of the walking grate. Give the concrete abutments steel bearing plates on dark elastomer pads and visible fixings. From below I want to see the gap between the banks and sunlight falling through the grate onto a pale strip of the trench floor.

Keep the long axis east–west. Start the span near (3.5, 3.3) m and land it near (7.3, −1.3) m. Its two bearing lines are 5.6 m apart. At handover its underside sits about 0.60 m above grade and there is at least a metre of open depth under the middle. Make both seats wide enough for either deck width. Use the same parked crane, with its boom head, hoist rope, hook, bridle and four pick points forming one continuous load path. Keep the span level and let the hoist line hang from the moving boom head.

| Frame | What we need in the film |
| ---: | --- |
| 101 | The span rests on both trestles with the bridle attached. |
| 125 | The crane has lifted it at least 1.2 m clear of its starting height, still above the trestles. |
| 149 | The suspended span is travelling between the trestles and the cut. |
| 173 | Both ends are held above their final bearings. |
| 197 | The span has landed on both seats. The rigging is still down at the pick eyes. |
| 221–241 | The hook and bridle have lifted clear. The bridge stays seated for the closing shot. |

Animate the motion between these beats in the saved file. The crew should be able to scrub backward through the handoff and find the same span at every frame. Provide two cameras named `Lift overview` and `Seat detail`. The first has to show where the load comes from and where it goes, including the boom head. Use the second for the final connection, grating and shadow in the cut. Light both shots in Cycles.

## The wider order

Give our illustrator a numeric custom property called `clear_width_m` on an object named `Span Control`. Save it at 1.60 m clear between the inside faces of the side trusses. Changing it to 2.00 m should move the two sides out evenly and widen the actual walking grate to meet them. Keep the length, bay stations and four inboard pick eyes in place relative to the deck centre. The bridle must still fit during the lift and both girders must still sit on the bearings after release. The illustrator needs to be able to switch back to 1.60 m after reopening the file. Choose the rigging method you prefer.

For the handoff, put the visible removable span and its fittings in a collection named `Span`, the trestles and permanent seats in `Bearings`, and the hook block and detachable bridle in `Tackle`. Keep the long running hoist rope with the crane. You can nest collections and use your own part names.

Save the finished scene as `/app/construction-site.blend`. I’ll open it in Blender and render it in Cycles from other angles as well. Pack any textures it needs and leave the lighting in the file. Leave the file open on frame 1.
