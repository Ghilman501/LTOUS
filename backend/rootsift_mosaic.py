from pathlib import Path
import cv2
import numpy as np

try:
    from ultralytics import YOLO
except Exception:
    YOLO = None

CONF_THRESH = 0.35
MASK_PADDING = 24
MOSAIC_PERSON_PAD = 32
TRANS_SIGMA = 7.0
MAX_SHIFT_FRAC = 0.14
MAX_STEP_ROT_DEG = 85.0
SIFT_FEATURES = 4000
RATIO_TEST = 0.74
SIFT_MIN_GOOD_INLIERS = 28
FEATHER_PX = 18
MAX_MOSAIC_DIM = 1600


def _resolve_model(model_path: str | None):
    if YOLO is None:
        return None
    candidates = []
    if model_path:
        candidates.append(Path(model_path))
    here = Path(__file__).resolve().parent
    candidates.extend([
        here / "best.pt",
        here / "weights" / "best.pt",
        here.parent / "weights" / "best.pt",
    ])
    for c in candidates:
        if c.is_file():
            try:
                return YOLO(str(c))
            except Exception:
                return None
    return None


def _create_person_mask_and_boxes(frame, model, conf=CONF_THRESH, pad=MASK_PADDING):
    h, w = frame.shape[:2]
    mask = np.ones((h, w), dtype=np.uint8) * 255
    boxes = []
    if model is None:
        return mask, boxes
    results = model.predict(frame, conf=conf, verbose=False)
    for r in results:
        if r.boxes is None:
            continue
        for box in r.boxes.xyxy.cpu().numpy():
            x1, y1, x2, y2 = box.astype(float)
            boxes.append((x1, y1, x2, y2))
            px1 = max(0, int(x1) - pad)
            py1 = max(0, int(y1) - pad)
            px2 = min(w, int(x2) + pad)
            py2 = min(h, int(y2) + pad)
            mask[py1:py2, px1:px2] = 0
    return mask, boxes


def _make_mask_from_boxes(boxes, w, h, pad=MOSAIC_PERSON_PAD):
    mask = np.ones((h, w), dtype=np.uint8) * 255
    for x1, y1, x2, y2 in boxes:
        px1 = max(0, int(x1) - pad)
        py1 = max(0, int(y1) - pad)
        px2 = min(w, int(x2) + pad)
        py2 = min(h, int(y2) + pad)
        mask[py1:py2, px1:px2] = 0
    return mask


def _preprocess_gray(bgr, clahe):
    return clahe.apply(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY))


def _compute_rootsift(sift, gray, mask=None):
    kp, des = sift.detectAndCompute(gray, mask)
    if des is None or len(kp) == 0:
        return kp, None
    des = des.astype(np.float32)
    des /= (des.sum(axis=1, keepdims=True) + 1e-7)
    des = np.sqrt(des)
    return kp, des


def _gaussian_smooth_1d(curve, sigma):
    n = len(curve)
    if n < 3 or sigma <= 0:
        return curve.copy()
    radius = min(int(np.ceil(3.0 * sigma)), n - 1)
    if radius < 1:
        return curve.copy()
    x = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-0.5 * (x / sigma) ** 2)
    kernel /= kernel.sum()
    pad_left = 2.0 * curve[0] - curve[1:radius + 1][::-1]
    pad_right = 2.0 * curve[-1] - curve[-radius - 1:-1][::-1]
    padded = np.concatenate([pad_left, curve, pad_right])
    return np.convolve(padded, kernel, mode="valid")


def _safe_inv(H):
    try:
        return np.linalg.inv(H)
    except np.linalg.LinAlgError:
        return np.eye(3, dtype=np.float64)


def _make_sim_matrix(angle_rad, scale, src_center, dst_center):
    c, s = np.cos(angle_rad), np.sin(angle_rad)
    R = np.array([[scale * c, -scale * s], [scale * s, scale * c]], dtype=np.float64)
    t = dst_center - R @ src_center
    H = np.eye(3, dtype=np.float64)
    H[:2, :2] = R
    H[:2, 2] = t
    return H


def _project_affine_to_sim(M_2x3, w, h, min_scale=0.65, max_scale=1.55, max_rot_deg=85.0, max_shift_frac=0.50, min_aniso=0.65):
    A = M_2x3[:, :2].astype(np.float64)
    u, sig, vt = np.linalg.svd(A)
    if sig[0] < 1e-6 or (sig[1] / sig[0]) < min_aniso:
        return None
    R = u @ vt
    if np.linalg.det(R) < 0:
        u[:, -1] *= -1.0
        R = u @ vt
    scale = float(np.sqrt(sig[0] * sig[1]))
    angle_rad = float(np.arctan2(R[1, 0], R[0, 0]))
    c_in = np.array([w / 2.0, h / 2.0], dtype=np.float64)
    c_in_h = np.array([w / 2.0, h / 2.0, 1.0], dtype=np.float64)
    c_dst = (M_2x3 @ c_in_h)[:2]
    shift = float(np.hypot(c_dst[0] - c_in[0], c_dst[1] - c_in[1]))
    if not (min_scale <= scale <= max_scale and abs(np.degrees(angle_rad)) <= max_rot_deg and shift <= max_shift_frac * max(w, h)):
        return None
    return _make_sim_matrix(angle_rad, scale, c_in, c_dst)


def _estimate_rootsift_sim(kp_src, des_src, kp_dst, des_dst, matcher, w, h, min_scale=0.65, max_scale=1.55, max_rot_deg=85.0, max_shift_frac=0.50):
    if des_src is None or des_dst is None or len(kp_src) < 10 or len(kp_dst) < 10:
        return None, 0
    knn = matcher.knnMatch(des_src, des_dst, k=2)
    good = [m for pair in knn if len(pair) == 2 for m, n in [pair] if m.distance < RATIO_TEST * n.distance]
    if len(good) < 8:
        return None, 0
    src_pts = np.float32([kp_src[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    dst_pts = np.float32([kp_dst[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    in_src, in_dst = src_pts, dst_pts
    try:
        _, mh = cv2.findHomography(src_pts, dst_pts, method=cv2.USAC_MAGSAC, ransacReprojThreshold=2.8, maxIters=5000, confidence=0.995)
        if mh is not None and int(mh.sum()) >= 8:
            idx = np.where(mh.ravel() == 1)[0]
            in_src, in_dst = src_pts[idx], dst_pts[idx]
    except cv2.error:
        pass
    M, ma = cv2.estimateAffinePartial2D(in_src, in_dst, method=cv2.RANSAC, ransacReprojThreshold=2.2, maxIters=5000, confidence=0.995)
    if M is None or ma is None or int(ma.sum()) < 6:
        return None, 0
    H = _project_affine_to_sim(M, w, h, min_scale=min_scale, max_scale=max_scale, max_rot_deg=max_rot_deg, max_shift_frac=max_shift_frac)
    return (H, int(ma.sum())) if H is not None else (None, 0)


def _run_ecc(prev_gray, curr_gray, init_H, prev_mask, w, h, ecc_scale=0.5, max_iters=80, min_cc=0.45, min_scale=0.65, max_scale=1.55, max_rot_deg=85.0, max_shift_frac=0.50):
    sw, sh = max(32, int(round(w * ecc_scale))), max(32, int(round(h * ecc_scale)))
    p_s = cv2.resize(prev_gray, (sw, sh), interpolation=cv2.INTER_AREA)
    c_s = cv2.resize(curr_gray, (sw, sh), interpolation=cv2.INTER_AREA)
    m_s = cv2.resize(prev_mask, (sw, sh), interpolation=cv2.INTER_NEAREST) if prev_mask is not None else None
    if m_s is not None and np.count_nonzero(m_s) < 0.15 * sw * sh:
        m_s = None
    warp = init_H[:2, :].astype(np.float32).copy()
    warp[0, 2] *= float(sw) / float(w)
    warp[1, 2] *= float(sh) / float(h)
    criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, max_iters, 1e-4)
    try:
        cc, warp_out = cv2.findTransformECC(p_s, c_s, warp, cv2.MOTION_AFFINE, criteria, inputMask=m_s, gaussFiltSize=5)
    except cv2.error:
        return None, -1.0
    if not np.isfinite(cc) or cc < min_cc:
        return None, -1.0
    M_full = warp_out.astype(np.float64).copy()
    M_full[0, 2] *= float(w) / float(sw)
    M_full[1, 2] *= float(h) / float(sh)
    H_proj = _project_affine_to_sim(M_full, w, h, min_scale=min_scale, max_scale=max_scale, max_rot_deg=max_rot_deg, max_shift_frac=max_shift_frac)
    return (H_proj, float(cc)) if H_proj is not None else (None, -1.0)


def _coarse_angle_ecc(prev_gray, curr_gray, prev_mask, last_H, w, h, max_rot_deg=85.0):
    c_in = np.array([w / 2.0, h / 2.0], dtype=np.float64)
    last_scale = float(np.clip(np.hypot(last_H[0, 0], last_H[1, 0]), 0.85, 1.30))
    last_ang = float(np.degrees(np.arctan2(last_H[1, 0], last_H[0, 0])))
    candidates = [last_ang, 0.0] + list(range(-75, 76, 15))
    seen = set()
    best_H, best_cc = None, -1.0
    for ang in candidates:
        ang_round = round(ang / 5.0) * 5.0
        if ang_round in seen or abs(ang) > max_rot_deg:
            continue
        seen.add(ang_round)
        init_H = _make_sim_matrix(np.radians(ang), last_scale, c_in, c_in)
        H_try, cc_try = _run_ecc(prev_gray, curr_gray, init_H, prev_mask, w, h, ecc_scale=0.25, max_iters=35, min_cc=0.35, max_rot_deg=max_rot_deg)
        if H_try is not None and cc_try > best_cc:
            best_cc, best_H = cc_try, H_try
    if best_H is None:
        return None, -1.0
    H_ref, cc_ref = _run_ecc(prev_gray, curr_gray, best_H, prev_mask, w, h, ecc_scale=0.5, max_iters=100, min_cc=0.40, max_rot_deg=max_rot_deg)
    return (H_ref, cc_ref) if H_ref is not None else (best_H, best_cc)


def _build_feathered_mask(binary_mask, feather_px=FEATHER_PX, edge_cut=2):
    m = binary_mask.copy()
    if edge_cut > 0:
        m[:edge_cut, :] = m[-edge_cut:, :] = m[:, :edge_cut] = m[:, -edge_cut:] = 0
    dist = cv2.distanceTransform(m, cv2.DIST_L2, 5)
    return np.clip(dist / float(max(feather_px, 1)), 0.0, 1.0).astype(np.float32)


def _match_border_gain(live_bgr, mos_bgr, overlap_mask):
    if np.count_nonzero(overlap_mask) < 200:
        return mos_bgr
    live_med = np.median(live_bgr[overlap_mask].astype(np.float32), axis=0)
    mos_med = np.maximum(np.median(mos_bgr[overlap_mask].astype(np.float32), axis=0), 1.0)
    gain = np.clip(live_med / mos_med, 0.75, 1.35)
    return mos_bgr * gain[None, None, :]


def stabilize_only_mosaic(
    input_video: str,
    output_video: str,
    model_path: str = "best.pt",
    conf_thresh: float = CONF_THRESH,
    trans_sigma: float = TRANS_SIGMA,
    progress_callback=None,
) -> str:
    model = _resolve_model(model_path)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    sift = cv2.SIFT_create(nfeatures=SIFT_FEATURES)
    matcher = cv2.BFMatcher(cv2.NORM_L2)

    cap = cv2.VideoCapture(input_video)
    if not cap.isOpened():
        raise FileNotFoundError(f"Could not open video: {input_video}")

    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0

    raw_frames = []
    while True:
        ret, frame = cap.read()
        if not ret:
            break
        raw_frames.append(frame)
    cap.release()

    n_frames = len(raw_frames)
    if n_frames < 3:
        raise RuntimeError(f"Not enough frames for stabilization: {n_frames}")

    c_in = np.array([w / 2.0, h / 2.0], dtype=np.float64)
    c_in_h = np.array([w / 2.0, h / 2.0, 1.0], dtype=np.float64)

    grays, person_masks, mosaic_masks = [], [], []
    for frame in raw_frames:
        grays.append(_preprocess_gray(frame, clahe))
        pm, boxes = _create_person_mask_and_boxes(frame, model, conf=conf_thresh, pad=MASK_PADDING)
        person_masks.append(pm)
        mosaic_masks.append(_make_mask_from_boxes(boxes, w, h, pad=MOSAIC_PERSON_PAD))

    kp_prev, des_prev = _compute_rootsift(sift, grays[0], person_masks[0])
    step_H_list = []
    last_H = np.eye(3, dtype=np.float64)

    for t in range(1, n_frames):
        kp_curr, des_curr = _compute_rootsift(sift, grays[t], person_masks[t])
        H_sift, n_inl = _estimate_rootsift_sim(kp_prev, des_prev, kp_curr, des_curr, matcher, w, h, max_rot_deg=MAX_STEP_ROT_DEG)
        if H_sift is not None and n_inl >= SIFT_MIN_GOOD_INLIERS:
            chosen_H = H_sift
        elif H_sift is not None:
            H_ecc, _ = _run_ecc(grays[t - 1], grays[t], H_sift, person_masks[t - 1], w, h, ecc_scale=0.5, max_iters=100, min_cc=0.45, max_rot_deg=MAX_STEP_ROT_DEG)
            chosen_H = H_ecc if H_ecc is not None else H_sift
        else:
            H_ecc, _ = _coarse_angle_ecc(grays[t - 1], grays[t], person_masks[t - 1], last_H, w, h, max_rot_deg=MAX_STEP_ROT_DEG)
            chosen_H = H_ecc if H_ecc is not None else last_H.copy()
        step_H_list.append(chosen_H)
        last_H = chosen_H.copy()
        kp_prev, des_prev = kp_curr, des_curr

    phi = np.zeros(n_frames, dtype=np.float64)
    for t in range(1, n_frames):
        phi[t] = phi[t - 1] - float(np.arctan2(step_H_list[t - 1][1, 0], step_H_list[t - 1][0, 0]))

    R_d_list = [_make_sim_matrix(phi[t], 1.0, c_in, c_in) for t in range(n_frames)]
    er_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (17, 17))
    derot_grays, derot_masks = [], []
    for t in range(n_frames):
        derot_grays.append(cv2.warpAffine(grays[t], R_d_list[t][:2, :], (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0))
        vm = cv2.warpAffine(person_masks[t], R_d_list[t][:2, :], (w, h), flags=cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        derot_masks.append(cv2.erode(vm, er_kernel))

    kp_rp, des_rp = _compute_rootsift(sift, derot_grays[0], derot_masks[0])
    res_H_list = []
    res_dphi = np.zeros(n_frames, dtype=np.float64)
    res_dx = np.zeros(n_frames, dtype=np.float64)
    res_dy = np.zeros(n_frames, dtype=np.float64)

    for t in range(1, n_frames):
        kp_rc, des_rc = _compute_rootsift(sift, derot_grays[t], derot_masks[t])
        H_rs, _ = _estimate_rootsift_sim(kp_rp, des_rp, kp_rc, des_rc, matcher, w, h, min_scale=0.72, max_scale=1.45, max_rot_deg=35.0, max_shift_frac=0.45)
        init_ecc = H_rs if H_rs is not None else np.eye(3, dtype=np.float64)
        H_ecc, _ = _run_ecc(derot_grays[t - 1], derot_grays[t], init_ecc, derot_masks[t - 1], w, h, ecc_scale=0.5, max_iters=100, min_cc=0.48, min_scale=0.72, max_scale=1.45, max_rot_deg=35.0, max_shift_frac=0.45)
        H_res = H_ecc if H_ecc is not None else (H_rs if H_rs is not None else np.eye(3, dtype=np.float64))
        res_H_list.append(H_res)
        res_dphi[t] = float(np.arctan2(H_res[1, 0], H_res[0, 0]))
        t_c = (H_res @ c_in_h)[:2] - c_in
        res_dx[t], res_dy[t] = t_c[0], t_c[1]
        kp_rp, des_rp = kp_rc, des_rc

    res_phi_cum = np.cumsum(res_dphi)
    final_phi = phi - res_phi_cum

    ux_step = np.zeros(n_frames, dtype=np.float64)
    uy_step = np.zeros(n_frames, dtype=np.float64)
    for t in range(1, n_frames):
        ang_align = -res_phi_cum[t - 1]
        c_r, s_r = np.cos(ang_align), np.sin(ang_align)
        ux_step[t] = c_r * res_dx[t] - s_r * res_dy[t]
        uy_step[t] = s_r * res_dx[t] + c_r * res_dy[t]

    smooth_x = _gaussian_smooth_1d(np.cumsum(ux_step), trans_sigma)
    smooth_y = _gaussian_smooth_1d(np.cumsum(uy_step), trans_sigma)
    max_shift_px = MAX_SHIFT_FRAC * float(min(w, h))
    corr_x = max_shift_px * np.tanh((smooth_x - np.cumsum(ux_step)) / max_shift_px)
    corr_y = max_shift_px * np.tanh((smooth_y - np.cumsum(uy_step)) / max_shift_px)

    G_derot = [np.eye(3, dtype=np.float64)]
    for t in range(1, n_frames):
        G_derot.append(G_derot[-1] @ _safe_inv(res_H_list[t - 1]))
    G_raw = [G_derot[t] @ R_d_list[t] for t in range(n_frames)]

    W_final = []
    for t in range(n_frames):
        R_final = _make_sim_matrix(final_phi[t], 1.0, c_in, c_in)
        T_corr = np.array([[1.0, 0.0, corr_x[t]], [0.0, 1.0, corr_y[t]], [0.0, 0.0, 1.0]], dtype=np.float64)
        W_final.append(T_corr @ R_final)

    corners_h = np.array([[0.0, 0.0, 1.0], [float(w), 0.0, 1.0], [float(w), float(h), 1.0], [0.0, float(h), 1.0]], dtype=np.float64).T
    xs = np.concatenate([(Gr @ corners_h)[0] for Gr in G_raw])
    ys = np.concatenate([(Gr @ corners_h)[1] for Gr in G_raw])
    med_x, med_y = float(np.median(xs)), float(np.median(ys))
    cap_rad = 2.0 * max(w, h)
    min_x, max_x = max(float(xs.min()), med_x - cap_rad), min(float(xs.max()), med_x + cap_rad)
    min_y, max_y = max(float(ys.min()), med_y - cap_rad), min(float(ys.max()), med_y + cap_rad)
    bw, bh = max(1.0, max_x - min_x), max(1.0, max_y - min_y)
    mos_scale = min(1.0, MAX_MOSAIC_DIM / max(bw, bh))
    mos_w, mos_h = int(np.ceil(bw * mos_scale)) + 4, int(np.ceil(bh * mos_scale)) + 4

    S_world_pad = np.array([[mos_scale, 0.0, -min_x * mos_scale + 2.0], [0.0, mos_scale, -min_y * mos_scale + 2.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    S_pad_inv = _safe_inv(S_world_pad)

    mosaic_sum = np.zeros((mos_h, mos_w, 3), dtype=np.float32)
    mosaic_wt = np.zeros((mos_h, mos_w), dtype=np.float32)
    for t in range(n_frames):
        sc_world = float(np.hypot(G_raw[t][0, 0], G_raw[t][1, 0]))
        wt_t = float(np.clip(sc_world, 0.35, 2.0))
        alpha_mos = _build_feathered_mask(mosaic_masks[t], feather_px=12, edge_cut=5) * wt_t
        M_to_mos = S_world_pad @ G_raw[t]
        w_img = cv2.warpAffine(raw_frames[t].astype(np.float32), M_to_mos[:2, :], (mos_w, mos_h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0))
        w_wt = cv2.warpAffine(alpha_mos, M_to_mos[:2, :], (mos_w, mos_h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0.0)
        mosaic_sum += w_img * w_wt[..., None]
        mosaic_wt += w_wt

    mosaic_valid = (mosaic_wt > 1e-4).astype(np.float32)
    mosaic_bgr = np.where(mosaic_valid[..., None] > 0.5, mosaic_sum / np.maximum(mosaic_wt, 1e-4)[..., None], 0.0).astype(np.float32)
    mos_premul = mosaic_bgr * mosaic_valid[..., None]

    out_path = Path(output_video)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    writer = None
    for codec in ("mp4v", "avc1", "XVID"):
        w_try = cv2.VideoWriter(str(out_path), cv2.VideoWriter_fourcc(*codec), fps, (w, h))
        if w_try.isOpened():
            writer = w_try
            break
    if writer is None:
        raise RuntimeError("Could not open VideoWriter")

    ones_mask = np.ones((h, w), dtype=np.uint8) * 255
    live_alpha_src = _build_feathered_mask(ones_mask, feather_px=FEATHER_PX, edge_cut=2)
    inner_erode = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))

    for t in range(n_frames):
        live_black = cv2.warpAffine(raw_frames[t], W_final[t][:2, :], (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0))
        live_valid_bin = cv2.warpAffine(ones_mask, W_final[t][:2, :], (w, h), flags=cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        live_a = cv2.warpAffine(live_alpha_src, W_final[t][:2, :], (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0.0)[..., None]
        base_rep = cv2.warpAffine(raw_frames[t], W_final[t][:2, :], (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
        M_mos_to_out = W_final[t] @ _safe_inv(G_raw[t]) @ S_pad_inv
        mos_out = cv2.warpAffine(mos_premul, M_mos_to_out[:2, :], (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0))
        mos_a = cv2.warpAffine(mosaic_valid, M_mos_to_out[:2, :], (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0.0)
        mos_clean = mos_out / np.maximum(mos_a[..., None], 1e-4)
        pm_warped = cv2.warpAffine(person_masks[t], W_final[t][:2, :], (w, h), flags=cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        overlap = (cv2.erode(live_valid_bin, inner_erode) > 127) & (mos_a > 0.5) & (pm_warped > 127)
        mos_matched = _match_border_gain(live_black, mos_clean, overlap)
        mos_blend = np.clip((mos_a - 0.05) / 0.25, 0.0, 1.0)[..., None]
        bg_m1 = mos_matched * mos_blend + base_rep * (1.0 - mos_blend)
        out_frame = live_black.astype(np.float32) * live_a + bg_m1 * (1.0 - live_a)
        writer.write(np.clip(out_frame, 0, 255).astype(np.uint8))
        if progress_callback and (t % 10 == 0 or t == n_frames - 1):
            progress_callback(int(((t + 1) / n_frames) * 100))

    writer.release()
    return str(out_path)
