import { useEffect, useRef, useState } from "react";
import {
  ArrowLeft,
  CheckCircle2,
  MapPin,
  Send,
  ShoppingBag
} from "lucide-react";

import LocationPicker from "../components/LocationPicker";

import { createOrder, getQrAttribution } from "../services/api";
import visitorTracker from "../services/visitorTracker";
import { formatPrice, localized } from "../utils/format";
import { formatQuantity, itemLineTotal } from "../utils/pricing";

const emptyErrors = {};

export default function CheckoutPage({
  t,
  lang,
  items,
  total,
  telegramUser,
  onBack,
  onClearCart,
  onContinue,
  storeSettings
}) {
  const [name, setName] = useState(
    [telegramUser?.first_name, telegramUser?.last_name]
      .filter(Boolean)
      .join(" ")
  );
  const [phone, setPhone] = useState("");
  const [address, setAddress] = useState("");
  const [deliveryDistrict, setDeliveryDistrict] = useState("");
  const [comment, setComment] = useState("");
  const [coords, setCoords] = useState(null);
  const [locationError, setLocationError] = useState(false);
  const [districtPointError, setDistrictPointError] = useState("");
  const [locating, setLocating] = useState(false);
  const districtCheckSeq = useRef(0);
  const [errors, setErrors] = useState(emptyErrors);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState("");
  const [created, setCreated] = useState(null);

  useEffect(() => {
    visitorTracker.trackCheckoutStart(items, total);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (created) {
    return (
      <main>
        <div className="success-card">
          <CheckCircle2 size={46} className="success-icon" />
          <h2>{t("successTitle")}</h2>
          <p className="success-number">{created.number}</p>
          <p>
            {t("successText", {
              number: created.number,
              phone
            })}
          </p>
          <p className="success-hint">{t("successHint")}</p>
          <button className="primary-button" type="button" onClick={onContinue}>
            {t("continueShopping")}
          </button>
        </div>
      </main>
    );
  }

  if (items.length === 0) {
    return (
      <main>
        <BackBar t={t} onBack={onBack} />
        <div className="empty-state">
          <ShoppingBag size={30} />
          <p className="empty-title">{t("cartEmpty")}</p>
          <button className="primary-button" type="button" onClick={onContinue}>
            {t("goShopping")}
          </button>
        </div>
      </main>
    );
  }

  const requestLocation = () => {
    setLocationError(false);
    setDistrictPointError("");

    if (!navigator.geolocation) {
      setLocationError(true);
      return;
    }

    setLocating(true);

    navigator.geolocation.getCurrentPosition(
      async (position) => {
        await applyCoordsWithDistrictCheck(
          {
            latitude: position.coords.latitude,
            longitude: position.coords.longitude
          },
          deliveryDistrict
        );
        setLocating(false);
      },
      () => {
        setLocationError(true);
        setLocating(false);
      },
      { enableHighAccuracy: true, timeout: 12000, maximumAge: 60000 }
    );
  };

  const deliveryDistricts = (() => {
    const raw = String(storeSettings?.delivery_districts || "").trim();
    if (!raw) return [];
    try {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) return parsed.map((x) => String(x).trim()).filter(Boolean);
    } catch {}
    return raw.split(/\r?\n|,/).map((x) => x.trim()).filter(Boolean);
  })();

  const normalizeDistrictName = (value) =>
    String(value || "")
      .toLowerCase()
      .replace(/['`"ʻʼ'']/g, "")
      .replace(/[^\p{L}\p{N}\s-]/gu, " ")
      .replace(/\b(tuman|tumani|tumani|shahar|shahri|shahari|district|city|rayon|район|город|шахар|туман)\b/gu, " ")
      .replace(/\s+/g, " ")
      .trim();

  const pointMatchesDistrict = async (latitude, longitude, districtName) => {
    if (!districtName) return { ok: true };
    const url = `https://nominatim.openstreetmap.org/reverse?format=jsonv2&lat=${encodeURIComponent(latitude)}&lon=${encodeURIComponent(longitude)}&zoom=14&addressdetails=1&accept-language=uz,ru,en`;
    const response = await fetch(url, { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error("geocode_failed");
    const data = await response.json();
    const a = data?.address || {};
    const candidates = [
      data?.name,
      a.city,
      a.town,
      a.village,
      a.county,
      a.state_district,
      a.municipality,
      a.city_district,
      a.district,
      a.suburb,
      a.neighbourhood,
      a.hamlet,
    ]
      .filter(Boolean)
      .map(normalizeDistrictName)
      .filter(Boolean);
    const wanted = normalizeDistrictName(districtName);
    if (!wanted) return { ok: true };
    if (candidates.length === 0) return { ok: true };
    const ok = candidates.some((c) => c === wanted || c.includes(wanted) || wanted.includes(c));
    return { ok, candidates };
  };

  const applyCoordsWithDistrictCheck = async (nextCoords, districtOverride = deliveryDistrict) => {
    const seq = ++districtCheckSeq.current;
    if (!nextCoords) {
      setCoords(null);
      setDistrictPointError("");
      return true;
    }
    setLocationError(false);

    const selectedDistrict = String(districtOverride || "").trim();
    if (deliveryDistricts.length > 0 && selectedDistrict) {
      try {
        const result = await pointMatchesDistrict(nextCoords.latitude, nextCoords.longitude, selectedDistrict);
        if (seq !== districtCheckSeq.current) return false;
        if (!result.ok) {
          setCoords(null);
          setDistrictPointError(t("districtLocationError", { district: selectedDistrict }));
          return false;
        }
      } catch {
        // If reverse geocoding is unavailable, don't block checkout.
        if (seq !== districtCheckSeq.current) return false;
        setDistrictPointError("");
        setCoords(nextCoords);
        return true;
      }
    }

    if (seq !== districtCheckSeq.current) return false;
    setDistrictPointError("");
    setCoords(nextCoords);
    return true;
  };

  const validate = () => {
    const next = {};

    if (name.trim().length < 2) next.name = t("nameError");
    if (phone.replace(/\D/g, "").length < 7) next.phone = t("phoneError");
    if (address.trim().length < 3) next.address = t("addressError");
    if (deliveryDistricts.length > 0 && !deliveryDistrict) next.deliveryDistrict = t("districtError");

    setErrors(next);
    return Object.keys(next).length === 0;
  };

  const handleSubmit = async (event) => {
    event.preventDefault();

    if (districtPointError) {
      return;
    }

    if (!validate() || submitting) {
      return;
    }

    if (deliveryDistricts.length > 0 && deliveryDistrict && coords) {
      const ok = await applyCoordsWithDistrictCheck(coords, deliveryDistrict);
      if (!ok) {
        return;
      }
    }

    setSubmitting(true);
    setSubmitError("");

    try {
      const qrAttr = getQrAttribution();
      const order = await createOrder({
        customer_name: name.trim(),
        phone: phone.trim(),
        address: address.trim(),
        delivery_district: deliveryDistrict.trim(),
        comment: comment.trim(),
        latitude: coords?.latitude ?? null,
        longitude: coords?.longitude ?? null,
        telegram_id: telegramUser?.id ?? null,
        telegram_username: telegramUser?.username ?? null,
        qr_label: qrAttr?.token ?? null,
        qr_visitor_id: qrAttr?.visitor_id ?? null,
        items: items.map((item) => ({
          slug: item.slug,
          variant_id: item.variantId ?? null,
          color_id: item.colorId ?? null,
          width_cm: item.widthCm ?? null,
          height_cm: item.heightCm ?? null,
          meters: item.pricingType === "meter" ? item.meters ?? null : null,
          quantity: item.pricingType === "meter" ? 1 : item.qty
        }))
      });

      setCreated(order);
      visitorTracker.trackOrderCreated(order, {
        total,
        items: items.length
      });
      onClearCart();
      window.scrollTo(0, 0);
    } catch (error) {
      setSubmitError(error.message || t("orderError"));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main>
      <BackBar t={t} onBack={onBack} />

      <div className="page-heading">
        <span className="eyebrow">UY TEXTILE</span>
        <h2>{t("checkoutTitle")}</h2>
        <p>{t("checkoutSubtitle")}</p>
      </div>

      <form className="checkout-form" onSubmit={handleSubmit} noValidate>
        <section className="form-card">
          <label className="form-field">
            <span>{t("yourName")}</span>
            <input
              type="text"
              value={name}
              autoComplete="name"
              placeholder={t("yourName")}
              onChange={(event) => setName(event.target.value)}
            />
            {errors.name && <em>{errors.name}</em>}
          </label>

          <label className="form-field">
            <span>{t("phoneLabel")}</span>
            <input
              type="tel"
              value={phone}
              autoComplete="tel"
              inputMode="tel"
              placeholder={t("phonePlaceholder")}
              onChange={(event) => setPhone(event.target.value)}
            />
            {errors.phone && <em>{errors.phone}</em>}
          </label>

          <label className="form-field">
            <span>{t("addressLabel")}</span>
            <input
              type="text"
              value={address}
              autoComplete="street-address"
              placeholder={t("addressPlaceholder")}
              onChange={(event) => setAddress(event.target.value)}
            />
            {errors.address && <em>{errors.address}</em>}
          </label>

          {deliveryDistricts.length > 0 && (
            <label className="form-field">
              <span>{t("deliveryDistrict")}</span>
              <select
                value={deliveryDistrict}
                onChange={async (event) => {
                  const nextDistrict = event.target.value;
                  setDeliveryDistrict(nextDistrict);
                  setErrors((prev) => ({ ...prev, deliveryDistrict: "" }));
                  if (coords) {
                    await applyCoordsWithDistrictCheck(coords, nextDistrict);
                  } else {
                    setDistrictPointError("");
                  }
                }}
              >
                <option value="">{t("selectDistrict")}</option>
                {deliveryDistricts.map((d) => <option key={d} value={d}>{d}</option>)}
              </select>
              {errors.deliveryDistrict && <em>{errors.deliveryDistrict}</em>}
            </label>
          )}

          <label className="form-field">
            <span>{t("commentLabel")}</span>
            <textarea
              rows={2}
              value={comment}
              placeholder={t("commentPlaceholder")}
              onChange={(event) => setComment(event.target.value)}
            />
          </label>
        </section>

        <section className="form-card">
          <div className="form-card-head">
            <div>
              <h3>{t("locationLabel")}</h3>
              <p>{t("locationHint")}</p>
            </div>
            <MapPin size={19} className="form-card-icon" />
          </div>

          <LocationPicker
            coords={coords}
            onChange={(nextCoords) => {
              void applyCoordsWithDistrictCheck(nextCoords, deliveryDistrict);
            }}
            onUseMyLocation={requestLocation}
            locating={locating}
            t={t}
          />

          {districtPointError && <p className="form-error">{districtPointError}</p>}
          {locationError && <p className="form-error">{t("locationError")}</p>}
        </section>

        <section className="checkout-summary">
          {items.map((item) => {
            const isMeter = item.pricingType === "meter";
            const isArea = item.pricingType === "area";
            const quantityLabel = isMeter
              ? `${formatQuantity(item.meters)} ${t("meterUnit")}`
              : isArea
                ? `${item.qty} × ${formatQuantity(item.widthCm)}×${formatQuantity(
                    item.heightCm
                  )} ${t("cmShort")}`
                : `${item.qty} ×`;

            return (
              <div className="checkout-line" key={item.key}>
                <span>
                  {quantityLabel} {localized(item, "name", lang)}
                  {!isArea && item.variantLabel
                    ? ` · ${item.variantLabel.replace("см", t("cmShort"))}`
                    : ""}
                </span>
                <strong>{formatPrice(itemLineTotal(item), lang)}</strong>
              </div>
            );
          })}

          <div className="summary-row">
            <span>{t("orderTotal")}</span>
            <strong>{formatPrice(total, lang)}</strong>
          </div>
          <p className="delivery-note">{t("checkoutNote")}</p>
        </section>

        {submitError && <p className="form-error">{submitError}</p>}

        <button className="add-button" type="submit" disabled={submitting}>
          <Send size={17} />
          {submitting ? t("placing") : t("placeOrder")}
        </button>
      </form>
    </main>
  );
}

function BackBar({ t, onBack }) {
  return (
    <button className="back-button" type="button" onClick={onBack}>
      <ArrowLeft size={18} />
      {t("back")}
    </button>
  );
}
