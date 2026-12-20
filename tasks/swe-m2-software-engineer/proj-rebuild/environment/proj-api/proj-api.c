/* proj-api: runs calls to PROJ's C API (proj.h) listed on standard input, one per line, and
 * prints what each returns. Fields are separated by tabs. Objects a call creates are numbered
 * $1, $2, ... in order and can be passed to later calls. `proj-api --help` lists the calls.
 *
 * Output: each call prints "[line] name", then its results, one per line, indented by two
 * spaces. A call that creates an object prints "-> $N <type>" or "-> NULL". When PROJ reports an
 * error, "errno <n>: <message>" follows. Doubles are printed with %.15g. File names are printed
 * without their directory. A call naming an object that does not exist prints "no object $N"
 * and does nothing else. */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <proj.h>

#define MAXOBJ 4096
#define MAXARG 64

static PJ_CONTEXT *ctx;
static PJ *objs[MAXOBJ + 1];
static int nobj;
static PJ_OBJ_LIST *lists[MAXOBJ + 1];
static int nlist;
static PJ *helper; /* resets the context's error state */

static const char *TYPE_NAMES[] = {
    "UNKNOWN", "ELLIPSOID", "PRIME_MERIDIAN", "GEODETIC_REFERENCE_FRAME",
    "DYNAMIC_GEODETIC_REFERENCE_FRAME", "VERTICAL_REFERENCE_FRAME",
    "DYNAMIC_VERTICAL_REFERENCE_FRAME", "DATUM_ENSEMBLE", "CRS", "GEODETIC_CRS",
    "GEOCENTRIC_CRS", "GEOGRAPHIC_CRS", "GEOGRAPHIC_2D_CRS", "GEOGRAPHIC_3D_CRS", "VERTICAL_CRS",
    "PROJECTED_CRS", "COMPOUND_CRS", "TEMPORAL_CRS", "ENGINEERING_CRS", "BOUND_CRS", "OTHER_CRS",
    "CONVERSION", "TRANSFORMATION", "CONCATENATED_OPERATION", "OTHER_COORDINATE_OPERATION",
    "TEMPORAL_DATUM", "ENGINEERING_DATUM", "PARAMETRIC_DATUM", "DERIVED_PROJECTED_CRS",
    "COORDINATE_METADATA"};
static const char *CS_NAMES[] = {"UNKNOWN", "CARTESIAN", "ELLIPSOIDAL", "VERTICAL", "SPHERICAL",
                                 "ORDINAL", "PARAMETRIC", "DATETIMETEMPORAL", "TEMPORALCOUNT",
                                 "TEMPORALMEASURE"};

/* ---- printing ---------------------------------------------------------------------------- */

static void pd(const char *label, double v) { printf("  %s %.15g\n", label, v); }
static void ps(const char *label, const char *s) { printf("  %s %s\n", label, s ? s : "(null)"); }
static void pi(const char *label, long v) { printf("  %s %ld\n", label, v); }

static const char *base(const char *path) {
    if (!path) return NULL;
    const char *s = strrchr(path, '/');
    return s ? s + 1 : path;
}

static const char *type_name(PJ_TYPE t) {
    return (t >= 0 && (size_t)t < sizeof TYPE_NAMES / sizeof *TYPE_NAMES) ? TYPE_NAMES[t] : "?";
}

static void report_errno(PJ *p) {
    int e = p ? proj_errno(p) : proj_context_errno(ctx);
    if (e) printf("  errno %d: %s\n", e, proj_context_errno_string(ctx, e));
}

static void reset_errno(PJ *p) {
    if (p) proj_errno_reset(p);
    proj_errno_reset(helper);
}

/* Stores a created object and prints its number and type. */
static int keep(PJ *p) {
    if (!p) {
        printf("  -> NULL\n");
        report_errno(NULL);
        return 0;
    }
    if (nobj == MAXOBJ) {
        proj_destroy(p);
        printf("  -> too many objects\n");
        return 0;
    }
    objs[++nobj] = p;
    printf("  -> $%d %s\n", nobj, type_name(proj_get_type(p)));
    return nobj;
}

static void keep_list(PJ_OBJ_LIST *l) {
    if (!l) {
        printf("  -> NULL list\n");
        report_errno(NULL);
        return;
    }
    lists[++nlist] = l;
    int n = proj_list_get_count(l);
    printf("  -> list @%d count %d\n", nlist, n);
}

static void print_string_list(const char *label, PROJ_STRING_LIST l, int limit) {
    int n = 0;
    if (l)
        for (char **s = l; *s; s++) n++;
    printf("  %s count %d\n", label, n);
    for (int i = 0; i < n && i < limit; i++) printf("    %s\n", l[i]);
    proj_string_list_destroy(l);
}

/* ---- arguments ---------------------------------------------------------------------------- */

typedef struct {
    int n;
    char *v[MAXARG];
} Args;

static PJ *obj(const char *a) {
    if (!a || a[0] != '$') return NULL;
    int i = atoi(a + 1);
    return (i >= 1 && i <= nobj) ? objs[i] : NULL;
}

static PJ_OBJ_LIST *list_arg(const char *a) {
    if (!a || a[0] != '@') return NULL;
    int i = atoi(a + 1);
    return (i >= 1 && i <= nlist) ? lists[i] : NULL;
}

static const char *arg(Args *a, int i) { return i < a->n ? a->v[i] : NULL; }
static double darg(Args *a, int i) { return i < a->n ? strtod(a->v[i], NULL) : 0.0; }
static int iarg(Args *a, int i) { return i < a->n ? atoi(a->v[i]) : 0; }
/* "-" stands for NULL. */
static const char *sarg(Args *a, int i) {
    const char *s = arg(a, i);
    return (s && strcmp(s, "-") == 0) ? NULL : s;
}

/* Arguments from i on, as a NULL-terminated option list (KEY=VALUE). */
static const char *const *opts(Args *a, int i) {
    static const char *o[MAXARG + 1];
    int k = 0;
    for (; i < a->n && k < MAXARG; i++) o[k++] = a->v[i];
    o[k] = NULL;
    return o;
}

static PJ_DIRECTION dir(const char *s) {
    if (!s) return PJ_FWD;
    if (strcmp(s, "inv") == 0) return PJ_INV;
    if (strcmp(s, "ident") == 0) return PJ_IDENT;
    return PJ_FWD;
}

static PJ_COORD coord(Args *a, int i) {
    return proj_coord(darg(a, i), darg(a, i + 1), darg(a, i + 2), darg(a, i + 3));
}

static void pcoord(const char *label, PJ_COORD c) {
    printf("  %s %.15g %.15g %.15g %.15g\n", label, c.v[0], c.v[1], c.v[2], c.v[3]);
}

/* ---- calls -------------------------------------------------------------------------------- */

typedef void (*Handler)(Args *);

static void c_create(Args *a) { keep(proj_create(ctx, arg(a, 0))); }

static void c_create_argv(Args *a) { keep(proj_create_argv(ctx, a->n, a->v)); }

static void c_crs_to_crs(Args *a) {
    PJ_AREA *area = NULL;
    if (a->n >= 6) {
        area = proj_area_create();
        proj_area_set_bbox(area, darg(a, 2), darg(a, 3), darg(a, 4), darg(a, 5));
    }
    keep(proj_create_crs_to_crs(ctx, arg(a, 0), arg(a, 1), area));
    if (area) proj_area_destroy(area);
}

static void c_crs_to_crs_pj(Args *a) {
    keep(proj_create_crs_to_crs_from_pj(ctx, obj(arg(a, 0)), obj(arg(a, 1)), NULL, opts(a, 2)));
}

static void c_normalize(Args *a) { keep(proj_normalize_for_visualization(ctx, obj(arg(a, 0)))); }

static void c_clone(Args *a) { keep(proj_clone(ctx, obj(arg(a, 0)))); }

static void c_from_wkt(Args *a) {
    PROJ_STRING_LIST warnings = NULL, errors = NULL;
    keep(proj_create_from_wkt(ctx, arg(a, 0), opts(a, 1), &warnings, &errors));
    print_string_list("warnings", warnings, 20);
    print_string_list("grammar_errors", errors, 20);
}

static void c_from_database(Args *a) {
    keep(proj_create_from_database(ctx, arg(a, 0), arg(a, 1), (PJ_CATEGORY)iarg(a, 2), iarg(a, 3),
                                   NULL));
}

static void c_trans(Args *a) {
    PJ *p = obj(arg(a, 0));
    if (!p) return;
    pcoord("coord", proj_trans(p, dir(arg(a, 1)), coord(a, 2)));
    report_errno(p);
}

static void c_trans_array(Args *a) {
    PJ *p = obj(arg(a, 0));
    if (!p) return;
    size_t n = (size_t)(a->n - 2) / 4;
    PJ_COORD c[16];
    if (n > 16) n = 16;
    for (size_t i = 0; i < n; i++) c[i] = coord(a, 2 + 4 * (int)i);
    pi("return", proj_trans_array(p, dir(arg(a, 1)), n, c));
    for (size_t i = 0; i < n; i++) pcoord("coord", c[i]);
    report_errno(p);
}

static void c_trans_bounds(Args *a) {
    PJ *p = obj(arg(a, 0));
    if (!p) return;
    double x0, y0, x1, y1;
    int r = proj_trans_bounds(ctx, p, dir(arg(a, 1)), darg(a, 2), darg(a, 3), darg(a, 4), darg(a, 5),
                              &x0, &y0, &x1, &y1, iarg(a, 6));
    pi("return", r);
    if (r) printf("  bounds %.15g %.15g %.15g %.15g\n", x0, y0, x1, y1);
    report_errno(p);
}

static void c_roundtrip(Args *a) {
    PJ *p = obj(arg(a, 0));
    if (!p) return;
    PJ_COORD c = coord(a, 3);
    pd("distance", proj_roundtrip(p, dir(arg(a, 1)), iarg(a, 2), &c));
    report_errno(p);
}

static void c_angular(Args *a) {
    PJ *p = obj(arg(a, 0));
    if (!p) return;
    PJ_DIRECTION d = dir(arg(a, 1));
    pi("angular_input", proj_angular_input(p, d));
    pi("angular_output", proj_angular_output(p, d));
    pi("degree_input", proj_degree_input(p, d));
    pi("degree_output", proj_degree_output(p, d));
}

static void c_factors(Args *a) {
    PJ *p = obj(arg(a, 0));
    if (!p) return;
    PJ_COORD lp = proj_coord(proj_torad(darg(a, 1)), proj_torad(darg(a, 2)), 0, 0);
    PJ_FACTORS f = proj_factors(p, lp);
    pd("meridional_scale", f.meridional_scale);
    pd("parallel_scale", f.parallel_scale);
    pd("areal_scale", f.areal_scale);
    pd("angular_distortion", f.angular_distortion);
    pd("meridian_parallel_angle", f.meridian_parallel_angle);
    pd("meridian_convergence", f.meridian_convergence);
    pd("tissot_semimajor", f.tissot_semimajor);
    pd("tissot_semiminor", f.tissot_semiminor);
    printf("  partials %.15g %.15g %.15g %.15g\n", f.dx_dlam, f.dx_dphi, f.dy_dlam, f.dy_dphi);
    report_errno(p);
}

static void c_geod(Args *a) {
    PJ *p = obj(arg(a, 0));
    if (!p) return;
    PJ_COORD x = proj_coord(proj_torad(darg(a, 1)), proj_torad(darg(a, 2)), 0, 0);
    PJ_COORD y = proj_coord(proj_torad(darg(a, 3)), proj_torad(darg(a, 4)), 0, 0);
    PJ_COORD g = proj_geod(p, x, y);
    printf("  geod %.15g %.15g %.15g\n", g.geod.s, g.geod.a1, g.geod.a2);
    pd("lp_dist", proj_lp_dist(p, x, y));
    pd("lpz_dist", proj_lpz_dist(p, x, y));
    report_errno(p);
}

static void c_geod_direct(Args *a) {
    PJ *p = obj(arg(a, 0));
    if (!p) return;
    PJ_COORD x = proj_coord(proj_torad(darg(a, 1)), proj_torad(darg(a, 2)), 0, 0);
    PJ_COORD g = proj_geod_direct(p, x, proj_torad(darg(a, 3)), darg(a, 4));
    printf("  position %.15g %.15g %.15g\n", proj_todeg(g.v[0]), proj_todeg(g.v[1]),
           proj_todeg(g.v[2]));
    report_errno(p);
}

static void c_xy_dist(Args *a) {
    PJ_COORD x = proj_coord(darg(a, 0), darg(a, 1), darg(a, 2), 0);
    PJ_COORD y = proj_coord(darg(a, 3), darg(a, 4), darg(a, 5), 0);
    pd("xy_dist", proj_xy_dist(x, y));
    pd("xyz_dist", proj_xyz_dist(x, y));
}

static void c_dmstor(Args *a) {
    char *rest = NULL;
    double r = proj_dmstor(arg(a, 0) ? arg(a, 0) : "", &rest);
    pd("radians", r);
    ps("rest", rest);
}

static void c_rtodms(Args *a) {
    char buf[64];
    const char *pos = arg(a, 1), *neg = arg(a, 2);
    ps("dms", proj_rtodms2(buf, sizeof buf, darg(a, 0), pos ? pos[0] : 'N', neg ? neg[0] : 'S'));
}

static void c_angles(Args *a) {
    pd("torad", proj_torad(darg(a, 0)));
    pd("todeg", proj_todeg(darg(a, 0)));
}

static void c_info(Args *a) {
    (void)a;
    PJ_INFO i = proj_info();
    printf("  version %d.%d.%d\n", i.major, i.minor, i.patch);
    ps("release", i.release);
    ps("version", i.version);
}

static void c_pj_info(Args *a) {
    PJ *p = obj(arg(a, 0));
    if (!p) return;
    PJ_PROJ_INFO i = proj_pj_info(p);
    ps("id", i.id);
    ps("description", i.description);
    ps("definition", i.definition);
    pi("has_inverse", i.has_inverse);
    pd("accuracy", i.accuracy);
}

static void c_grid_info(Args *a) {
    PJ_GRID_INFO g = proj_grid_info(arg(a, 0) ? arg(a, 0) : "");
    ps("gridname", g.gridname);
    ps("filename", base(g.filename));
    ps("format", g.format);
    printf("  lowerleft %.15g %.15g\n", proj_todeg(g.lowerleft.lam), proj_todeg(g.lowerleft.phi));
    printf("  upperright %.15g %.15g\n", proj_todeg(g.upperright.lam), proj_todeg(g.upperright.phi));
    printf("  size %d %d\n", g.n_lon, g.n_lat);
    printf("  cellsize %.15g %.15g\n", proj_todeg(g.cs_lon), proj_todeg(g.cs_lat));
}

static void c_errno_string(Args *a) { ps("string", proj_context_errno_string(ctx, iarg(a, 0))); }

static void c_init_rules(Args *a) {
    proj_context_use_proj4_init_rules(ctx, iarg(a, 0));
    pi("use_proj4_init_rules", proj_context_get_use_proj4_init_rules(ctx, 0));
}

static void c_lists(Args *a) {
    const char *what = arg(a, 0) ? arg(a, 0) : "";
    if (strcmp(what, "operations") == 0) {
        for (const PJ_OPERATIONS *o = proj_list_operations(); o->id; o++)
            printf("    %s\n", o->id);
    } else if (strcmp(what, "ellps") == 0) {
        for (const PJ_ELLPS *e = proj_list_ellps(); e->id; e++)
            printf("    %s\t%s\t%s\t%s\n", e->id, e->major, e->ell, e->name);
    } else if (strcmp(what, "prime_meridians") == 0) {
        for (const PJ_PRIME_MERIDIANS *m = proj_list_prime_meridians(); m->id; m++)
            printf("    %s\t%s\n", m->id, m->defn);
    }
}

/* -- ISO 19111 objects -- */

static void c_describe(Args *a) {
    PJ *p = obj(arg(a, 0));
    if (!p) return;
    ps("name", proj_get_name(p));
    ps("type", type_name(proj_get_type(p)));
    pi("is_crs", proj_is_crs(p));
    pi("is_deprecated", proj_is_deprecated(p));
    for (int i = 0; proj_get_id_auth_name(p, i); i++)
        printf("  id %s:%s\n", proj_get_id_auth_name(p, i), proj_get_id_code(p, i));
    ps("remarks", proj_get_remarks(p));
    int n = proj_get_domain_count(p);
    pi("domains", n);
    for (int i = 0; i < n; i++) {
        double w, s, e, no;
        const char *area = NULL;
        ps("scope", proj_get_scope_ex(p, i));
        if (proj_get_area_of_use_ex(ctx, p, i, &w, &s, &e, &no, &area))
            printf("  area %.15g %.15g %.15g %.15g %s\n", w, s, e, no, area ? area : "(null)");
    }
    report_errno(p);
}

static void c_wkt(Args *a) {
    PJ *p = obj(arg(a, 0));
    if (!p) return;
    const char *s = proj_as_wkt(ctx, p, (PJ_WKT_TYPE)iarg(a, 1), opts(a, 2));
    printf("%s\n", s ? s : "  (null)");
    report_errno(p);
}

static void c_projstr(Args *a) {
    PJ *p = obj(arg(a, 0));
    if (!p) return;
    const char *s = proj_as_proj_string(ctx, p, iarg(a, 1) == 4 ? PJ_PROJ_4 : PJ_PROJ_5, opts(a, 2));
    printf("%s\n", s ? s : "  (null)");
    report_errno(p);
}

static void c_projjson(Args *a) {
    PJ *p = obj(arg(a, 0));
    if (!p) return;
    const char *s = proj_as_projjson(ctx, p, opts(a, 1));
    printf("%s\n", s ? s : "  (null)");
    report_errno(p);
}

static void c_equiv(Args *a) {
    PJ *x = obj(arg(a, 0)), *y = obj(arg(a, 1));
    if (!x || !y) return;
    pi("equivalent", proj_is_equivalent_to_with_ctx(ctx, x, y, (PJ_COMPARISON_CRITERION)iarg(a, 2)));
}

static void print_list(PJ_OBJ_LIST *l, const int *confidence, int limit) {
    int n = proj_list_get_count(l);
    pi("count", n);
    for (int i = 0; i < n && i < limit; i++) {
        PJ *o = proj_list_get(ctx, l, i);
        const char *auth = proj_get_id_auth_name(o, 0), *code = proj_get_id_code(o, 0);
        printf("    %s:%s %s", auth ? auth : "-", code ? code : "-", proj_get_name(o));
        if (confidence) printf(" (%d)", confidence[i]);
        printf("\n");
        proj_destroy(o);
    }
}

static void c_identify(Args *a) {
    PJ *p = obj(arg(a, 0));
    if (!p) return;
    int *confidence = NULL;
    PJ_OBJ_LIST *l = proj_identify(ctx, p, sarg(a, 1), NULL, &confidence);
    if (l) {
        print_list(l, confidence, 20);
        proj_int_list_destroy(confidence);
        proj_list_destroy(l);
    } else {
        printf("  -> NULL list\n");
        report_errno(p);
    }
}

static void c_non_deprecated(Args *a) {
    PJ *p = obj(arg(a, 0));
    if (!p) return;
    PJ_OBJ_LIST *l = proj_get_non_deprecated(ctx, p);
    if (l) {
        print_list(l, NULL, 20);
        proj_list_destroy(l);
    } else {
        printf("  -> NULL list\n");
    }
}

/* Calls that take one object and return one. */
typedef PJ *(*Getter)(PJ_CONTEXT *, const PJ *);
static PJ *get_ellipsoid(PJ_CONTEXT *c, const PJ *p) { return proj_get_ellipsoid(c, p); }
static PJ *get_pm(PJ_CONTEXT *c, const PJ *p) { return proj_get_prime_meridian(c, p); }
static PJ *get_source(PJ_CONTEXT *c, const PJ *p) { return proj_get_source_crs(c, p); }
static PJ *get_target(PJ_CONTEXT *c, const PJ *p) { return proj_get_target_crs(c, p); }
static PJ *get_inverse(PJ_CONTEXT *c, const PJ *p) { return proj_coordoperation_create_inverse(c, p); }
static PJ *get_bound(PJ_CONTEXT *c, const PJ *p) { return proj_crs_create_bound_crs_to_WGS84(c, p, NULL); }
static PJ *get_promote(PJ_CONTEXT *c, const PJ *p) { return proj_crs_promote_to_3D(c, NULL, p); }
static PJ *get_demote(PJ_CONTEXT *c, const PJ *p) { return proj_crs_demote_to_2D(c, NULL, p); }

static const struct {
    const char *name;
    Getter get;
} GETTERS[] = {
    {"geodetic_crs", proj_crs_get_geodetic_crs},
    {"horizontal_datum", proj_crs_get_horizontal_datum},
    {"datum", proj_crs_get_datum},
    {"datum_ensemble", proj_crs_get_datum_ensemble},
    {"datum_forced", proj_crs_get_datum_forced},
    {"coordinate_system", proj_crs_get_coordinate_system},
    {"coordoperation", proj_crs_get_coordoperation},
    {"ellipsoid", get_ellipsoid},
    {"prime_meridian", get_pm},
    {"source_crs", get_source},
    {"target_crs", get_target},
    {"inverse", get_inverse},
    {"bound_to_wgs84", get_bound},
    {"promote_3d", get_promote},
    {"demote_2d", get_demote},
};

static void c_get(Args *a) {
    const char *what = arg(a, 0);
    PJ *p = obj(arg(a, 1));
    if (!what || !p) return;
    for (size_t i = 0; i < sizeof GETTERS / sizeof *GETTERS; i++)
        if (strcmp(GETTERS[i].name, what) == 0) {
            keep(GETTERS[i].get(ctx, p));
            return;
        }
    printf("  unknown getter %s\n", what);
}

static void c_sub_crs(Args *a) { keep(proj_crs_get_sub_crs(ctx, obj(arg(a, 0)), iarg(a, 1))); }

static void c_concat_step(Args *a) {
    PJ *p = obj(arg(a, 0));
    if (!p) return;
    pi("step_count", proj_concatoperation_get_step_count(ctx, p));
    if (a->n > 1) keep(proj_concatoperation_get_step(ctx, p, iarg(a, 1)));
}

static void c_cs(Args *a) {
    PJ *cs = obj(arg(a, 0));
    if (!cs) return;
    int t = proj_cs_get_type(ctx, cs);
    ps("cs_type", (t >= 0 && (size_t)t < sizeof CS_NAMES / sizeof *CS_NAMES) ? CS_NAMES[t] : "?");
    int n = proj_cs_get_axis_count(ctx, cs);
    pi("axis_count", n);
    for (int i = 0; i < n; i++) {
        const char *name, *abbrev, *direction, *unit, *uauth, *ucode;
        double conv;
        if (proj_cs_get_axis_info(ctx, cs, i, &name, &abbrev, &direction, &conv, &unit, &uauth,
                                  &ucode))
            printf("  axis %s|%s|%s|%.15g|%s|%s:%s\n", name, abbrev, direction, conv, unit,
                   uauth ? uauth : "-", ucode ? ucode : "-");
    }
    report_errno(cs);
}

static void c_ellipsoid_params(Args *a) {
    PJ *e = obj(arg(a, 0));
    if (!e) return;
    double sa, sb, rf;
    int computed;
    if (proj_ellipsoid_get_parameters(ctx, e, &sa, &sb, &computed, &rf)) {
        pd("semi_major", sa);
        pd("semi_minor", sb);
        pi("semi_minor_computed", computed);
        pd("inv_flattening", rf);
    }
    report_errno(e);
}

static void c_pm_params(Args *a) {
    PJ *m = obj(arg(a, 0));
    if (!m) return;
    double lon, conv;
    const char *unit;
    if (proj_prime_meridian_get_parameters(ctx, m, &lon, &conv, &unit)) {
        pd("longitude", lon);
        pd("unit_conv_factor", conv);
        ps("unit_name", unit);
    }
    report_errno(m);
}

static void c_operation(Args *a) {
    PJ *op = obj(arg(a, 0));
    if (!op) return;
    const char *mname, *mauth, *mcode;
    if (proj_coordoperation_get_method_info(ctx, op, &mname, &mauth, &mcode))
        printf("  method %s %s:%s\n", mname, mauth ? mauth : "-", mcode ? mcode : "-");
    pd("accuracy", proj_coordoperation_get_accuracy(ctx, op));
    pi("instantiable", proj_coordoperation_is_instantiable(ctx, op));
    pi("has_ballpark", proj_coordoperation_has_ballpark_transformation(ctx, op));
    pi("needs_time", proj_coordoperation_requires_per_coordinate_input_time(ctx, op));
    int n = proj_coordoperation_get_param_count(ctx, op);
    pi("param_count", n);
    for (int i = 0; i < n; i++) {
        const char *name, *auth, *code, *vs, *un, *uauth, *ucode, *ucat;
        double v, conv;
        if (proj_coordoperation_get_param(ctx, op, i, &name, &auth, &code, &v, &vs, &conv, &un,
                                          &uauth, &ucode, &ucat))
            printf("  param %s|%s:%s|%.15g|%s|%.15g|%s|%s\n", name, auth ? auth : "-",
                   code ? code : "-", v, vs ? base(vs) : "-", conv, un ? un : "-",
                   ucat ? ucat : "-");
    }
    n = proj_coordoperation_get_grid_used_count(ctx, op);
    pi("grid_count", n);
    for (int i = 0; i < n; i++) {
        const char *sn, *fn, *pkg, *url;
        int dd, ol, av;
        if (proj_coordoperation_get_grid_used(ctx, op, i, &sn, &fn, &pkg, &url, &dd, &ol, &av))
            printf("  grid %s|%s|%s|%s|%d|%d|%d\n", sn, fn && *fn ? base(fn) : "-",
                   pkg && *pkg ? pkg : "-", url && *url ? url : "-", dd, ol, av);
    }
    double t[7];
    if (proj_coordoperation_get_towgs84_values(ctx, op, t, 7, 0))
        printf("  towgs84 %.15g %.15g %.15g %.15g %.15g %.15g %.15g\n", t[0], t[1], t[2], t[3],
               t[4], t[5], t[6]);
    reset_errno(op);
}

static void c_param_index(Args *a) {
    PJ *op = obj(arg(a, 0));
    if (op) pi("index", proj_coordoperation_get_param_index(ctx, op, arg(a, 1) ? arg(a, 1) : ""));
}

static void c_ensemble(Args *a) {
    PJ *e = obj(arg(a, 0));
    if (!e) return;
    int n = proj_datum_ensemble_get_member_count(ctx, e);
    pi("member_count", n);
    pd("accuracy", proj_datum_ensemble_get_accuracy(ctx, e));
    for (int i = 0; i < n; i++) {
        PJ *m = proj_datum_ensemble_get_member(ctx, e, i);
        ps("member", m ? proj_get_name(m) : NULL);
        proj_destroy(m);
    }
}

static void c_frame_epoch(Args *a) {
    PJ *d = obj(arg(a, 0));
    if (d) pd("frame_reference_epoch", proj_dynamic_datum_get_frame_reference_epoch(ctx, d));
    reset_errno(d);
}

static void c_crs_flags(Args *a) {
    PJ *c = obj(arg(a, 0));
    if (!c) return;
    pi("is_derived", proj_is_derived_crs(ctx, c));
    pi("crs_is_derived", proj_crs_is_derived(ctx, c));
    pi("has_point_motion_operation", proj_crs_has_point_motion_operation(ctx, c));
    reset_errno(c);
}

static void c_alter_name(Args *a) { keep(proj_alter_name(ctx, obj(arg(a, 0)), arg(a, 1))); }
static void c_alter_id(Args *a) { keep(proj_alter_id(ctx, obj(arg(a, 0)), arg(a, 1), arg(a, 2))); }

static void c_alter_linear(Args *a) {
    keep(proj_crs_alter_cs_linear_unit(ctx, obj(arg(a, 0)), arg(a, 1), darg(a, 2), sarg(a, 3),
                                       sarg(a, 4)));
}

static void c_alter_angular(Args *a) {
    keep(proj_crs_alter_cs_angular_unit(ctx, obj(arg(a, 0)), arg(a, 1), darg(a, 2), sarg(a, 3),
                                        sarg(a, 4)));
}

static void c_alter_params_linear(Args *a) {
    keep(proj_crs_alter_parameters_linear_unit(ctx, obj(arg(a, 0)), arg(a, 1), darg(a, 2),
                                               sarg(a, 3), sarg(a, 4), iarg(a, 5)));
}

static void c_alter_geodetic(Args *a) {
    keep(proj_crs_alter_geodetic_crs(ctx, obj(arg(a, 0)), obj(arg(a, 1))));
}

static void c_compound(Args *a) {
    keep(proj_create_compound_crs(ctx, arg(a, 0), obj(arg(a, 1)), obj(arg(a, 2))));
}

static void c_suggest_code(Args *a) {
    PJ *p = obj(arg(a, 0));
    if (!p) return;
    char *s = proj_suggests_code_for(ctx, p, arg(a, 1), iarg(a, 2), NULL);
    ps("code", s);
    proj_string_destroy(s);
}

/* -- construction -- */

static void c_cs_ellipsoidal_2d(Args *a) {
    keep(proj_create_ellipsoidal_2D_cs(ctx, (PJ_ELLIPSOIDAL_CS_2D_TYPE)iarg(a, 0), sarg(a, 1),
                                       darg(a, 2)));
}

static void c_cs_ellipsoidal_3d(Args *a) {
    keep(proj_create_ellipsoidal_3D_cs(ctx, (PJ_ELLIPSOIDAL_CS_3D_TYPE)iarg(a, 0), sarg(a, 1),
                                       darg(a, 2), sarg(a, 3), darg(a, 4)));
}

static void c_cs_cartesian_2d(Args *a) {
    keep(proj_create_cartesian_2D_cs(ctx, (PJ_CARTESIAN_CS_2D_TYPE)iarg(a, 0), sarg(a, 1),
                                     darg(a, 2)));
}

static void c_geographic_crs(Args *a) {
    keep(proj_create_geographic_crs(ctx, arg(a, 0), arg(a, 1), arg(a, 2), darg(a, 3), darg(a, 4),
                                    arg(a, 5), darg(a, 6), sarg(a, 7), darg(a, 8), obj(arg(a, 9))));
}

static void c_geocentric_crs(Args *a) {
    keep(proj_create_geocentric_crs(ctx, arg(a, 0), arg(a, 1), arg(a, 2), darg(a, 3), darg(a, 4),
                                    arg(a, 5), darg(a, 6), sarg(a, 7), darg(a, 8), sarg(a, 9),
                                    darg(a, 10)));
}

static void c_projected_crs(Args *a) {
    keep(proj_create_projected_crs(ctx, arg(a, 0), obj(arg(a, 1)), obj(arg(a, 2)), obj(arg(a, 3))));
}

static void c_conv_utm(Args *a) { keep(proj_create_conversion_utm(ctx, iarg(a, 0), iarg(a, 1))); }

static void c_conv_tmerc(Args *a) {
    keep(proj_create_conversion_transverse_mercator(ctx, darg(a, 0), darg(a, 1), darg(a, 2),
                                                    darg(a, 3), darg(a, 4), "Degree",
                                                    0.0174532925199433, "Metre", 1.0));
}

static void c_conv_lcc2sp(Args *a) {
    keep(proj_create_conversion_lambert_conic_conformal_2sp(
        ctx, darg(a, 0), darg(a, 1), darg(a, 2), darg(a, 3), darg(a, 4), darg(a, 5), "Degree",
        0.0174532925199433, "Metre", 1.0));
}

static void c_conv_laea(Args *a) {
    keep(proj_create_conversion_lambert_azimuthal_equal_area(ctx, darg(a, 0), darg(a, 1), darg(a, 2),
                                                             darg(a, 3), "Degree",
                                                             0.0174532925199433, "Metre", 1.0));
}

static void c_conv_stere(Args *a) {
    keep(proj_create_conversion_polar_stereographic_variant_a(ctx, darg(a, 0), darg(a, 1),
                                                              darg(a, 2), darg(a, 3), darg(a, 4),
                                                              "Degree", 0.0174532925199433,
                                                              "Metre", 1.0));
}

static void c_conv_merc(Args *a) {
    keep(proj_create_conversion_mercator_variant_a(ctx, darg(a, 0), darg(a, 1), darg(a, 2),
                                                   darg(a, 3), darg(a, 4), "Degree",
                                                   0.0174532925199433, "Metre", 1.0));
}

/* -- database -- */

static void c_authorities(Args *a) {
    (void)a;
    print_string_list("authorities", proj_get_authorities_from_database(ctx), 100);
}

static void c_codes(Args *a) {
    print_string_list("codes", proj_get_codes_from_database(ctx, arg(a, 0), (PJ_TYPE)iarg(a, 1),
                                                            iarg(a, 2)),
                      iarg(a, 3));
}

static void c_crs_info(Args *a) {
    PROJ_CRS_LIST_PARAMETERS *params = proj_get_crs_list_parameters_create();
    PJ_TYPE types[8];
    size_t nt = 0;
    params->allow_deprecated = iarg(a, 1);
    if (a->n >= 6) {
        params->bbox_valid = 1;
        params->west_lon_degree = darg(a, 2);
        params->south_lat_degree = darg(a, 3);
        params->east_lon_degree = darg(a, 4);
        params->north_lat_degree = darg(a, 5);
        params->crs_area_of_use_contains_bbox = iarg(a, 6);
    }
    for (int i = 7; i < a->n && nt < 8; i++) types[nt++] = (PJ_TYPE)iarg(a, i);
    if (nt) {
        params->types = types;
        params->typesCount = nt;
    }
    int n = 0;
    PROJ_CRS_INFO **l = proj_get_crs_info_list_from_database(ctx, sarg(a, 0), params, &n);
    pi("count", n);
    for (int i = 0; i < n && i < 30; i++)
        printf("    %s:%s|%s|%s|%d|%s|%s|%s\n", l[i]->auth_name, l[i]->code, l[i]->name,
               type_name(l[i]->type), l[i]->deprecated, l[i]->area_name ? l[i]->area_name : "-",
               l[i]->projection_method_name ? l[i]->projection_method_name : "-",
               l[i]->celestial_body_name ? l[i]->celestial_body_name : "-");
    proj_crs_info_list_destroy(l);
    proj_get_crs_list_parameters_destroy(params);
}

static void c_units(Args *a) {
    int n = 0;
    PROJ_UNIT_INFO **l = proj_get_units_from_database(ctx, sarg(a, 0), sarg(a, 1), iarg(a, 2), &n);
    pi("count", n);
    for (int i = 0; i < n && i < 60; i++)
        printf("    %s:%s|%s|%s|%.15g|%s|%d\n", l[i]->auth_name, l[i]->code, l[i]->name,
               l[i]->category, l[i]->conv_factor, l[i]->proj_short_name ? l[i]->proj_short_name : "-",
               l[i]->deprecated);
    proj_unit_list_destroy(l);
}

static void c_uom(Args *a) {
    const char *name, *category;
    double conv;
    if (proj_uom_get_info_from_database(ctx, arg(a, 0), arg(a, 1), &name, &conv, &category))
        printf("  uom %s|%.15g|%s\n", name, conv, category);
    else
        printf("  uom not found\n");
    reset_errno(NULL);
}

static void c_grid_db(Args *a) {
    const char *full, *pkg, *url;
    int dd, ol, av;
    if (proj_grid_get_info_from_database(ctx, arg(a, 0), &full, &pkg, &url, &dd, &ol, &av))
        printf("  grid %s|%s|%s|%d|%d|%d\n", full && *full ? base(full) : "-",
               pkg && *pkg ? pkg : "-", url && *url ? url : "-", dd, ol, av);
    else
        printf("  grid not found\n");
}

static void c_celestial(Args *a) {
    int n = 0;
    PROJ_CELESTIAL_BODY_INFO **l = proj_get_celestial_body_list_from_database(ctx, sarg(a, 0), &n);
    pi("count", n);
    for (int i = 0; i < n && i < 200; i++) printf("    %s|%s\n", l[i]->auth_name, l[i]->name);
    proj_celestial_body_list_destroy(l);
}

static void c_geoid_models(Args *a) {
    print_string_list("geoid_models", proj_get_geoid_models_from_database(ctx, arg(a, 0), arg(a, 1), NULL),
                      50);
}

static void c_query_geodetic(Args *a) {
    PJ_OBJ_LIST *l = proj_query_geodetic_crs_from_datum(ctx, sarg(a, 0), arg(a, 1), arg(a, 2), sarg(a, 3));
    if (l) {
        print_list(l, NULL, 30);
        proj_list_destroy(l);
    } else {
        printf("  -> NULL list\n");
    }
}

static void c_db_metadata(Args *a) { ps("value", proj_context_get_database_metadata(ctx, arg(a, 0))); }

static void c_wkt_dialect(Args *a) {
    pi("dialect", proj_context_guess_wkt_dialect(ctx, arg(a, 0) ? arg(a, 0) : ""));
}

/* -- operation factory -- */

/* operations $src $tgt [KEY=VALUE ...]: AUTH, ACCURACY, AREA=w,s,e,n, AREA_NAME, CRS_EXTENT,
 * SPATIAL, GRID, INTERMEDIATE, BALLPARK, SUPERSEDED */
static void c_operations(Args *a) {
    PJ *s = obj(arg(a, 0)), *t = obj(arg(a, 1));
    if (!s || !t) return;
    const char *auth = NULL;
    for (int i = 2; i < a->n; i++)
        if (strncmp(a->v[i], "AUTH=", 5) == 0) auth = a->v[i] + 5;
    PJ_OPERATION_FACTORY_CONTEXT *f = proj_create_operation_factory_context(ctx, auth);
    for (int i = 2; i < a->n; i++) {
        const char *o = a->v[i], *v = strchr(o, '=');
        if (!v) continue;
        v++;
        if (strncmp(o, "ACCURACY=", 9) == 0)
            proj_operation_factory_context_set_desired_accuracy(ctx, f, strtod(v, NULL));
        else if (strncmp(o, "AREA=", 5) == 0) {
            double w, so, e, n;
            if (sscanf(v, "%lf,%lf,%lf,%lf", &w, &so, &e, &n) == 4)
                proj_operation_factory_context_set_area_of_interest(ctx, f, w, so, e, n);
        } else if (strncmp(o, "AREA_NAME=", 10) == 0)
            proj_operation_factory_context_set_area_of_interest_name(ctx, f, v);
        else if (strncmp(o, "CRS_EXTENT=", 11) == 0)
            proj_operation_factory_context_set_crs_extent_use(ctx, f, (PROJ_CRS_EXTENT_USE)atoi(v));
        else if (strncmp(o, "SPATIAL=", 8) == 0)
            proj_operation_factory_context_set_spatial_criterion(ctx, f, (PROJ_SPATIAL_CRITERION)atoi(v));
        else if (strncmp(o, "GRID=", 5) == 0)
            proj_operation_factory_context_set_grid_availability_use(ctx, f,
                                                                    (PROJ_GRID_AVAILABILITY_USE)atoi(v));
        else if (strncmp(o, "INTERMEDIATE=", 13) == 0)
            proj_operation_factory_context_set_allow_use_intermediate_crs(ctx, f,
                                                                         (PROJ_INTERMEDIATE_CRS_USE)atoi(v));
        else if (strncmp(o, "BALLPARK=", 9) == 0)
            proj_operation_factory_context_set_allow_ballpark_transformations(ctx, f, atoi(v));
        else if (strncmp(o, "SUPERSEDED=", 11) == 0)
            proj_operation_factory_context_set_discard_superseded(ctx, f, atoi(v));
    }
    PJ_OBJ_LIST *l = proj_create_operations(ctx, s, t, f);
    proj_operation_factory_context_destroy(f);
    if (!l) {
        printf("  -> NULL list\n");
        report_errno(NULL);
        return;
    }
    keep_list(l);
    int n = proj_list_get_count(l);
    for (int i = 0; i < n && i < 40; i++) {
        PJ *o = proj_list_get(ctx, l, i);
        printf("    %s|%.15g|%d|%d\n", proj_get_name(o), proj_coordoperation_get_accuracy(ctx, o),
               proj_coordoperation_is_instantiable(ctx, o),
               proj_coordoperation_has_ballpark_transformation(ctx, o));
        proj_destroy(o);
    }
    reset_errno(NULL);
}

static void c_list_get(Args *a) {
    PJ_OBJ_LIST *l = list_arg(arg(a, 0));
    if (l) keep(proj_list_get(ctx, l, iarg(a, 1)));
}

static void c_suggested(Args *a) {
    PJ_OBJ_LIST *l = list_arg(arg(a, 0));
    if (l) pi("index", proj_get_suggested_operation(ctx, l, dir(arg(a, 1)), coord(a, 2)));
}

static void c_last_op(Args *a) {
    PJ *p = obj(arg(a, 0));
    if (!p) return;
    PJ *o = proj_trans_get_last_used_operation(p);
    if (o) {
        ps("name", proj_get_name(o));
        proj_destroy(o);
    } else {
        printf("  -> NULL\n");
    }
}

/* -- network -- */

static void c_network(Args *a) {
    if (a->n > 0) proj_context_set_enable_network(ctx, iarg(a, 0));
    pi("network_enabled", proj_context_is_network_enabled(ctx));
}

static void c_endpoint(Args *a) {
    if (a->n > 0) proj_context_set_url_endpoint(ctx, arg(a, 0));
    ps("endpoint", proj_context_get_url_endpoint(ctx));
}

static void c_user_dir(Args *a) {
    ps("user_writable_directory", proj_context_get_user_writable_directory(ctx, iarg(a, 0)));
}

static void c_grid_cache(Args *a) {
    const char *what = arg(a, 0) ? arg(a, 0) : "";
    if (strcmp(what, "enable") == 0) proj_grid_cache_set_enable(ctx, iarg(a, 1));
    else if (strcmp(what, "max_size") == 0) proj_grid_cache_set_max_size(ctx, iarg(a, 1));
    else if (strcmp(what, "ttl") == 0) proj_grid_cache_set_ttl(ctx, iarg(a, 1));
    else if (strcmp(what, "clear") == 0) proj_grid_cache_clear(ctx);
    printf("  grid_cache %s\n", what);
}

static void c_download_needed(Args *a) {
    pi("download_needed", proj_is_download_needed(ctx, arg(a, 0) ? arg(a, 0) : "", iarg(a, 1)));
    report_errno(NULL);
}

static void c_download(Args *a) {
    pi("downloaded", proj_download_file(ctx, arg(a, 0) ? arg(a, 0) : "", iarg(a, 1), NULL, NULL));
    report_errno(NULL);
}

static void c_destroy(Args *a) {
    PJ *p = obj(arg(a, 0));
    if (!p) return;
    proj_destroy(p);
    objs[atoi(arg(a, 0) + 1)] = NULL;
}

static const struct {
    const char *name;
    Handler fn;
    const char *usage;
} CALLS[] = {
    {"create", c_create, "DEFINITION"},
    {"create_argv", c_create_argv, "ARG..."},
    {"crs_to_crs", c_crs_to_crs, "SOURCE TARGET [WEST SOUTH EAST NORTH]"},
    {"crs_to_crs_pj", c_crs_to_crs_pj, "$SOURCE $TARGET [OPTION...]"},
    {"normalize", c_normalize, "$OBJ"},
    {"clone", c_clone, "$OBJ"},
    {"from_wkt", c_from_wkt, "WKT [OPTION...]"},
    {"from_database", c_from_database, "AUTH CODE CATEGORY USE_ALTERNATIVE_GRID_NAMES"},
    {"destroy", c_destroy, "$OBJ"},
    {"trans", c_trans, "$OP fwd|inv|ident X Y Z T"},
    {"trans_array", c_trans_array, "$OP fwd|inv|ident X Y Z T [X Y Z T ...]"},
    {"trans_bounds", c_trans_bounds, "$OP fwd|inv XMIN YMIN XMAX YMAX DENSIFY"},
    {"roundtrip", c_roundtrip, "$OP fwd|inv N X Y Z T"},
    {"angular", c_angular, "$OP fwd|inv"},
    {"factors", c_factors, "$OP LON LAT (degrees)"},
    {"geod", c_geod, "$OP LON1 LAT1 LON2 LAT2 (degrees)"},
    {"geod_direct", c_geod_direct, "$OP LON LAT AZIMUTH DISTANCE (degrees, metres)"},
    {"xy_dist", c_xy_dist, "X1 Y1 Z1 X2 Y2 Z2"},
    {"dmstor", c_dmstor, "TEXT"},
    {"rtodms", c_rtodms, "RADIANS POS NEG"},
    {"angles", c_angles, "VALUE"},
    {"info", c_info, ""},
    {"pj_info", c_pj_info, "$OP"},
    {"grid_info", c_grid_info, "GRIDNAME"},
    {"errno_string", c_errno_string, "ERRNO"},
    {"init_rules", c_init_rules, "0|1"},
    {"lists", c_lists, "operations|ellps|prime_meridians"},
    {"describe", c_describe, "$OBJ"},
    {"wkt", c_wkt, "$OBJ TYPE [OPTION...]"},
    {"projstr", c_projstr, "$OBJ 4|5 [OPTION...]"},
    {"projjson", c_projjson, "$OBJ [OPTION...]"},
    {"equiv", c_equiv, "$OBJ $OBJ CRITERION"},
    {"identify", c_identify, "$OBJ AUTH|-"},
    {"non_deprecated", c_non_deprecated, "$OBJ"},
    {"get", c_get, "WHAT $OBJ"},
    {"sub_crs", c_sub_crs, "$CRS INDEX"},
    {"concat_step", c_concat_step, "$OP [INDEX]"},
    {"cs", c_cs, "$CS"},
    {"ellipsoid_params", c_ellipsoid_params, "$ELLIPSOID"},
    {"pm_params", c_pm_params, "$PRIME_MERIDIAN"},
    {"operation", c_operation, "$OP"},
    {"param_index", c_param_index, "$OP NAME"},
    {"ensemble", c_ensemble, "$ENSEMBLE"},
    {"frame_epoch", c_frame_epoch, "$DATUM"},
    {"crs_flags", c_crs_flags, "$CRS"},
    {"alter_name", c_alter_name, "$OBJ NAME"},
    {"alter_id", c_alter_id, "$OBJ AUTH CODE"},
    {"alter_linear", c_alter_linear, "$CRS UNIT FACTOR AUTH|- CODE|-"},
    {"alter_angular", c_alter_angular, "$CRS UNIT FACTOR AUTH|- CODE|-"},
    {"alter_params_linear", c_alter_params_linear, "$CRS UNIT FACTOR AUTH|- CODE|- CONVERT"},
    {"alter_geodetic", c_alter_geodetic, "$CRS $GEODETIC_CRS"},
    {"compound", c_compound, "NAME $HORIZONTAL $VERTICAL"},
    {"suggest_code", c_suggest_code, "$OBJ AUTH NUMERIC"},
    {"cs_ellipsoidal_2d", c_cs_ellipsoidal_2d, "TYPE UNIT FACTOR"},
    {"cs_ellipsoidal_3d", c_cs_ellipsoidal_3d, "TYPE ANGULAR_UNIT FACTOR LINEAR_UNIT FACTOR"},
    {"cs_cartesian_2d", c_cs_cartesian_2d, "TYPE UNIT FACTOR"},
    {"geographic_crs", c_geographic_crs,
     "NAME DATUM ELLIPSOID A RF PM PM_OFFSET PM_UNIT PM_FACTOR $CS"},
    {"geocentric_crs", c_geocentric_crs,
     "NAME DATUM ELLIPSOID A RF PM PM_OFFSET PM_UNIT PM_FACTOR UNIT FACTOR"},
    {"projected_crs", c_projected_crs, "NAME $GEODETIC_CRS $CONVERSION $CS"},
    {"conv_utm", c_conv_utm, "ZONE NORTH"},
    {"conv_tmerc", c_conv_tmerc, "LAT0 LON0 K FE FN"},
    {"conv_lcc2sp", c_conv_lcc2sp, "LAT0 LON0 LAT1 LAT2 FE FN"},
    {"conv_laea", c_conv_laea, "LAT0 LON0 FE FN"},
    {"conv_polar_stere", c_conv_stere, "LAT0 LON0 K FE FN"},
    {"conv_merc", c_conv_merc, "LAT0 LON0 K FE FN"},
    {"authorities", c_authorities, ""},
    {"codes", c_codes, "AUTH TYPE ALLOW_DEPRECATED LIMIT"},
    {"crs_info", c_crs_info, "AUTH|- ALLOW_DEPRECATED [W S E N CONTAINS [TYPE...]]"},
    {"units", c_units, "AUTH|- CATEGORY|- ALLOW_DEPRECATED"},
    {"uom", c_uom, "AUTH CODE"},
    {"grid_db", c_grid_db, "GRIDNAME"},
    {"celestial", c_celestial, "AUTH|-"},
    {"geoid_models", c_geoid_models, "AUTH CODE"},
    {"query_geodetic", c_query_geodetic, "CRS_AUTH|- DATUM_AUTH DATUM_CODE TYPE|-"},
    {"db_metadata", c_db_metadata, "KEY"},
    {"wkt_dialect", c_wkt_dialect, "WKT"},
    {"operations", c_operations, "$SOURCE $TARGET [KEY=VALUE...]"},
    {"list_get", c_list_get, "@LIST INDEX"},
    {"suggested", c_suggested, "@LIST fwd|inv X Y Z T"},
    {"last_op", c_last_op, "$OP"},
    {"network", c_network, "[0|1]"},
    {"endpoint", c_endpoint, "[URL]"},
    {"user_dir", c_user_dir, "CREATE"},
    {"grid_cache", c_grid_cache, "enable|max_size|ttl|clear [VALUE]"},
    {"download_needed", c_download_needed, "NAME IGNORE_TTL"},
    {"download", c_download, "NAME IGNORE_TTL"},
};

/* Unescapes \t, \n and \\ in a field. */
static void unescape(char *s) {
    char *o = s;
    for (; *s; s++) {
        if (*s == '\\' && s[1]) {
            s++;
            *o++ = *s == 't' ? '\t' : *s == 'n' ? '\n' : *s;
        } else {
            *o++ = *s;
        }
    }
    *o = 0;
}

static void usage(void) {
    printf("usage: proj-api < calls\n\n"
           "Each line is a call and its arguments, separated by tabs (\\t, \\n and \\\\ escape a\n"
           "tab, a newline and a backslash). Objects created are numbered $1, $2, ...; operation\n"
           "lists @1, @2, .... \"-\" passes NULL where the call allows it. Lines starting with #\n"
           "are ignored.\n\n");
    for (size_t i = 0; i < sizeof CALLS / sizeof *CALLS; i++)
        printf("  %-20s %s\n", CALLS[i].name, CALLS[i].usage);
}

int main(int argc, char **argv) {
    if (argc > 1) {
        usage();
        return strcmp(argv[1], "--help") == 0 || strcmp(argv[1], "-h") == 0 ? 0 : 1;
    }
    setvbuf(stdout, NULL, _IOLBF, 0);
    ctx = proj_context_create();
    helper = proj_create(ctx, "+proj=noop");
    char *line = NULL;
    size_t cap = 0;
    long lineno = 0;
    while (getline(&line, &cap, stdin) != -1) {
        lineno++;
        line[strcspn(line, "\r\n")] = 0;
        if (!line[0] || line[0] == '#') continue;
        Args a = {0};
        char *name = line, *tab = strchr(line, '\t');
        if (tab) {
            *tab = 0;
            char *p = tab + 1;
            while (a.n < MAXARG) {
                char *t = strchr(p, '\t');
                if (t) *t = 0;
                unescape(p);
                a.v[a.n++] = p;
                if (!t) break;
                p = t + 1;
            }
        }
        printf("[%ld] %s\n", lineno, name);
        size_t i = 0;
        for (; i < sizeof CALLS / sizeof *CALLS; i++)
            if (strcmp(CALLS[i].name, name) == 0) break;
        if (i == sizeof CALLS / sizeof *CALLS) {
            printf("  unknown call\n");
            continue;
        }
        int missing = 0;
        for (int k = 0; k < a.n && !missing; k++)
            if ((a.v[k][0] == '$' && a.v[k][1] && !obj(a.v[k])) ||
                (a.v[k][0] == '@' && a.v[k][1] && !list_arg(a.v[k]))) {
                printf("  no object %s\n", a.v[k]);
                missing = 1;
            }
        if (!missing) CALLS[i].fn(&a);
        fflush(stdout);
        reset_errno(NULL);
    }
    free(line);
    for (int i = 1; i <= nobj; i++) proj_destroy(objs[i]);
    for (int i = 1; i <= nlist; i++) proj_list_destroy(lists[i]);
    proj_destroy(helper);
    proj_context_destroy(ctx);
    return 0;
}
