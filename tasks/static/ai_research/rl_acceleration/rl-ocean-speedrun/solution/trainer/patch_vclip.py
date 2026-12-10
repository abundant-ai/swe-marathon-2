"""Value-clip gradient fix: no value gradient only where the clip is active (not where rounding says clipped > unclipped)."""
import sys
p = sys.argv[1]
s = open(p).read()
old = 'float d_val_pred = (v_loss_clipped > v_loss_unclipped) ? 0.0f : (val_pred - ret);'
assert s.count(old) == 1
s = s.replace(old, 'float d_val_pred = (v_loss_clipped > v_loss_unclipped && fabsf(v_error) > a.vf_clip_coef) ? 0.0f : (val_pred - ret);')
open(p, 'w').write(s)
