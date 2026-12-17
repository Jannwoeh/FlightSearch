"""
Email content builder for HTML and Plaintext flight alerts.
Features human-readable airport names, departure/arrival times, flight durations,
airlines, and direct booking guidance.
"""

from datetime import datetime
from typing import List, Tuple

from config import config
from database.models import Itinerary


def build_email_content(
    deals: List[Itinerary],
    is_status_update: bool = False,
) -> Tuple[str, str, str]:
    """
    Builds (subject, html_content, text_content).
    """
    now_str = datetime.now().strftime("%d.%m.%Y %H:%M")

    if not deals:
        subject = f"✈️ Flug-Suche Status: Noch keine Flüge unter {config.max_price_eur:.0f} € (August 2027)"
        text_body = (
            f"Flug-Suchlauf vom {now_str}\n"
            f"Ziel: Vietnam (12-14 Tage) + Asien-Stopover (3-4 Tage)\n"
            f"Reisezeitraum: August 2027 (Rückkehr spätestens 29.08.2027)\n\n"
            f"Aktueller Status:\n"
            f"Es wurden aktuell keine Flugkombinationen unter dem Maximalbudget von {config.max_price_eur:.0f} € gefunden.\n\n"
            f"Hinweis: Flugpläne für August/September 2027 werden von manchen Airlines schrittweise "
            f"ca. 330 bis 360 Tage im Voraus freigeschaltet. Der Suchlauf läuft weiterhin 2x täglich vollautomatisch weiter."
        )

        html_body = f"""
        <!DOCTYPE html>
        <html>
        <head>
          <meta charset="utf-8">
          <style>
            body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #f4f6f8; margin: 0; padding: 20px; }}
            .container {{ max-width: 680px; margin: 0 auto; background: #ffffff; border-radius: 8px; padding: 24px; box-shadow: 0 2px 8px rgba(0,0,0,0.06); }}
            .header {{ border-bottom: 2px solid #e2e8f0; padding-bottom: 16px; margin-bottom: 20px; }}
            .header h1 {{ margin: 0 0 6px 0; color: #1e293b; font-size: 22px; }}
            .info-box {{ background-color: #f1f5f9; border-left: 4px solid #3b82f6; padding: 14px; border-radius: 4px; color: #334155; margin-bottom: 16px; }}
            .footer {{ font-size: 12px; color: #94a3b8; text-align: center; margin-top: 24px; border-top: 1px solid #f1f5f9; padding-top: 16px; }}
          </style>
        </head>
        <body>
          <div class="container">
            <div class="header">
              <h1>✈️ Flug-Suche Status: August 2027</h1>
              <p style="margin: 0; color: #64748b; font-size: 14px;">Suchlauf vom {now_str}</p>
            </div>
            <div class="info-box">
              <strong>Aktueller Suchstatus:</strong><br>
              Im Moment wurden keine Multi-City-Kombinationen unter {config.max_price_eur:.0f} € gefunden.<br><br>
              <em>Hintergrund:</em> Flüge für August & September 2027 werden von vielen Airlines erst ca. 330–360 Tage vor Abflug eingespielt. Der Such-Bot läuft 2x täglich automatisch weiter und informiert dich sofort, sobald die ersten Tarife unter 800 € / 750 € auftauchen!
            </div>
            <div class="footer">
              Automatische Flugsuch-Pipeline &bull; Empfänger: {config.smtp_to}
            </div>
          </div>
        </body>
        </html>
        """
        return subject, html_body, text_body

    # We have deals!
    cheapest = deals[0].total_price
    top_deals_count = sum(1 for d in deals if d.is_top_deal)

    if top_deals_count > 0:
        subject = f"🔥 TOP-DEAL: Vietnam + Stopover ab {cheapest:.0f} € p.P. (August 2027)"
    else:
        subject = f"✈️ Flug-Alert: Günstige Vietnam-Kombinationen ab {cheapest:.0f} € p.P. (August 2027)"

    # Build Text Body
    text_lines = [
        "=" * 75,
        f"VIETNAM + ASIEN-STOPOVER FLUG-ALERT ({now_str})",
        f"Gefundene Deals: {len(deals)} | Günstigster Gesamtpreis: {cheapest:.2f} € pro Person",
        "=" * 75,
        "",
    ]

    for idx, d in enumerate(deals[:10], start=1):
        deal_badge = "[TOP-DEAL <= 750€]" if d.is_top_deal else "[DEAL <= 800€]"
        openjaw_note = f" (Gabelflug: Rückkehr nach {d.return_airport_name})" if d.is_different_return else ""
        text_lines.append(f"#{idx} {deal_badge} GESAMTPREIS: {d.total_price:.2f} € p.P.{openjaw_note}")
        text_lines.append(f"    Route: {d.origin_name} -> Stopover {d.stopover_hub_name} ({d.stopover_days} Tage) -> Vietnam ({d.vietnam_entry_name} -> {d.vietnam_exit_name}, {d.vietnam_days} Tage) -> {d.return_airport_name}")
        text_lines.append(f"    Reisezeit: {d.outbound_date} bis {d.return_arrival_date}")
        text_lines.append("    Flugabschnitte:")
        for leg_idx, leg in enumerate(d.legs, start=1):
            airlines_str = ", ".join(leg.airlines)
            flight_nos = ", ".join(s.flight_number for s in leg.segments if s.flight_number)
            text_lines.append(f"      Leg {leg_idx}: {leg.departure_date} | {leg.origin_name} -> {leg.destination_name}")
            text_lines.append(f"             Airline: {airlines_str} ({flight_nos}) | Dauer: {leg.duration_display}")
            text_lines.append(f"             Zeiten: Abflug {leg.departure_time_display} - Ankunft {leg.arrival_time_display}")
        text_lines.append("    Wo buchen:")
        if d.deep_links.get("google_flights"):
            text_lines.append(f"      Google Flights (Direkt zur Airline): {d.deep_links['google_flights']}")
        if d.deep_links.get("kayak"):
            text_lines.append(f"      Kayak: {d.deep_links['kayak']}")
        if d.deep_links.get("skyscanner"):
            text_lines.append(f"      Skyscanner: {d.deep_links['skyscanner']}")
        text_lines.append("-" * 75)

    text_body = "\n".join(text_lines)

    # Build HTML Body
    cards_html = []
    for idx, d in enumerate(deals[:10], start=1):
        badge_style = "background-color: #10b981; color: white;" if d.is_top_deal else "background-color: #3b82f6; color: white;"
        badge_text = "🟢 TOP-DEAL &le; 750 €" if d.is_top_deal else "🔵 DEAL &le; 800 €"

        openjaw_html = ""
        if d.is_different_return:
            openjaw_html = f"""
            <span style="background-color: #fef3c7; color: #92400e; font-size: 12px; font-weight: 600; padding: 4px 10px; border-radius: 4px; margin-left: 8px;">
              🔄 Gabelflug Europa: Rückkehr nach {d.return_airport_name}
            </span>
            """

        legs_rows = []
        for leg_idx, leg in enumerate(d.legs, start=1):
            airline_names = ", ".join(leg.airlines)
            flight_nos = ", ".join(s.flight_number for s in leg.segments if s.flight_number)
            layovers_info = f" (via {', '.join(leg.layover_airports)})" if leg.layover_airports else " (Direkt)"
            legs_rows.append(f"""
              <tr style="border-bottom: 1px solid #f1f5f9;">
                <td style="padding: 10px 12px; font-size: 13px; font-weight: 700; color: #1e293b; vertical-align: top;">Leg {leg_idx}</td>
                <td style="padding: 10px 12px; font-size: 13px; color: #334155; vertical-align: top;">
                  <strong>{leg.departure_date}</strong><br>
                  <span style="color: #64748b; font-size: 12px;">Dauer: {leg.duration_display}</span>
                </td>
                <td style="padding: 10px 12px; font-size: 13px; color: #0f172a; vertical-align: top;">
                  <strong>{leg.origin_name}</strong> &rarr; <strong>{leg.destination_name}</strong><br>
                  <span style="font-size: 12px; color: #0284c7;">Abflug: {leg.departure_time_display}</span> &bull; 
                  <span style="font-size: 12px; color: #64748b;">Ankunft: {leg.arrival_time_display}</span>
                </td>
                <td style="padding: 10px 12px; font-size: 13px; color: #334155; vertical-align: top;">
                  <strong style="color: #1e293b;">{airline_names}</strong><br>
                  <span style="font-size: 11px; color: #64748b;">Flug: {flight_nos}{layovers_info}</span>
                </td>
              </tr>
            """)

        legs_table_html = "".join(legs_rows)

        booking_buttons = []
        if d.deep_links.get("google_flights"):
            booking_buttons.append(
                f'<a href="{d.deep_links["google_flights"]}" target="_blank" style="display: inline-block; background-color: #1a73e8; color: #ffffff; text-decoration: none; padding: 9px 16px; border-radius: 6px; font-size: 13px; font-weight: 700; margin-right: 8px; margin-bottom: 6px;">✈️ Google Flights (Gesamt-Reise)</a>'
            )
        if d.deep_links.get("kayak"):
            booking_buttons.append(
                f'<a href="{d.deep_links["kayak"]}" target="_blank" style="display: inline-block; background-color: #ff690f; color: #ffffff; text-decoration: none; padding: 9px 14px; border-radius: 6px; font-size: 13px; font-weight: 600; margin-right: 8px; margin-bottom: 6px;">Kayak</a>'
            )
        if d.deep_links.get("skyscanner"):
            booking_buttons.append(
                f'<a href="{d.deep_links["skyscanner"]}" target="_blank" style="display: inline-block; background-color: #00a698; color: #ffffff; text-decoration: none; padding: 9px 14px; border-radius: 6px; font-size: 13px; font-weight: 600; margin-bottom: 6px;">Skyscanner</a>'
            )

        leg_buttons = []
        if d.deep_links.get("google_flights_leg1"):
            leg_buttons.append(f'<a href="{d.deep_links["google_flights_leg1"]}" target="_blank" style="display: inline-block; background-color: #ffffff; color: #0284c7; text-decoration: none; padding: 5px 10px; border-radius: 4px; font-size: 12px; font-weight: 600; margin-right: 6px; border: 1px solid #bae6fd;">Teilstrecke 1 prüfen</a>')
        if d.deep_links.get("google_flights_leg2"):
            leg_buttons.append(f'<a href="{d.deep_links["google_flights_leg2"]}" target="_blank" style="display: inline-block; background-color: #ffffff; color: #0284c7; text-decoration: none; padding: 5px 10px; border-radius: 4px; font-size: 12px; font-weight: 600; margin-right: 6px; border: 1px solid #bae6fd;">Teilstrecke 2 prüfen</a>')
        if d.deep_links.get("google_flights_leg3"):
            leg_buttons.append(f'<a href="{d.deep_links["google_flights_leg3"]}" target="_blank" style="display: inline-block; background-color: #ffffff; color: #0284c7; text-decoration: none; padding: 5px 10px; border-radius: 4px; font-size: 12px; font-weight: 600; border: 1px solid #bae6fd;">Teilstrecke 3 prüfen</a>')

        card = f"""
        <div style="background: #ffffff; border: 1px solid #cbd5e1; border-radius: 10px; margin-bottom: 24px; overflow: hidden; box-shadow: 0 2px 6px rgba(0,0,0,0.06);">
          <!-- Header Bar -->
          <div style="background: #f8fafc; padding: 14px 18px; border-bottom: 1px solid #e2e8f0; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap;">
            <div>
              <span style="{badge_style} font-size: 12px; font-weight: 800; padding: 4px 12px; border-radius: 4px; text-transform: uppercase; letter-spacing: 0.5px;">
                {badge_text}
              </span>
              {openjaw_html}
            </div>
            <div style="text-align: right;">
              <span style="font-size: 24px; font-weight: 900; color: #0f172a;">{d.total_price:.2f} &euro;</span>
              <span style="font-size: 12px; color: #64748b;"> gesamt p.P.</span>
            </div>
          </div>

          <!-- Trip Overview -->
          <div style="padding: 16px 18px;">
            <div style="background-color: #f1f5f9; padding: 10px 14px; border-radius: 6px; margin-bottom: 16px; font-size: 13px; color: #334155; line-height: 1.6;">
              📍 <strong>Reiseroute:</strong> {d.origin_name} &rarr; <strong>{d.stopover_hub_name} ({d.stopover_days} Tage Stopover)</strong> &rarr; <strong>Vietnam ({d.vietnam_days} Tage von {d.vietnam_entry_name} bis {d.vietnam_exit_name})</strong> &rarr; {d.return_airport_name}<br>
              📅 <strong>Reisedaten:</strong> {d.outbound_date} bis {d.return_arrival_date} (Rückkehr in Europa vor dem 29.08.2027)
            </div>

            <!-- Legs Table -->
            <table style="width: 100%; border-collapse: collapse; margin-bottom: 16px; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 6px; overflow: hidden;">
              <thead>
                <tr style="background: #f8fafc; text-align: left; font-size: 12px; color: #64748b; text-transform: uppercase; border-bottom: 1px solid #e2e8f0;">
                  <th style="padding: 8px 12px;">Flug</th>
                  <th style="padding: 8px 12px;">Datum & Dauer</th>
                  <th style="padding: 8px 12px;">Strecke & Uhrzeiten</th>
                  <th style="padding: 8px 12px;">Airline & Flugnummer</th>
                </tr>
              </thead>
              <tbody>
                {legs_table_html}
              </tbody>
            </table>

            <!-- Booking Section -->
            <div style="background: #fdfefe; border: 1px dashed #cbd5e1; padding: 12px 14px; border-radius: 6px;">
              <div style="font-size: 12px; font-weight: 700; color: #334155; margin-bottom: 8px; text-transform: uppercase;">
                🛒 Wo & wie buchen?
              </div>
              <div style="margin-bottom: 8px;">
                {''.join(booking_buttons)}
              </div>
              <div style="margin-bottom: 10px; font-size: 12px; color: #475569;">
                <strong>Falls Google Flights die Multistop-Reise nicht kombiniert bucht (z. B. bei getrennten Billigfliegern wie Scoot + Vietjet):</strong><br>
                <div style="margin-top: 6px;">
                  {''.join(leg_buttons)}
                </div>
              </div>
              <div style="font-size: 11px; color: #64748b; line-height: 1.4;">
                💡 <em>Buchungs-Tipp:</em> Über Google Flights gelangst du mit einem Klick direkt auf die Buchungsseite der durchführenden Airline (z. B. China Southern, Vietnam Airlines, Air China). Direktbuchungen bei den Airlines bieten den besten Kundenservice und flexibelste Stornobedingungen.
              </div>
            </div>
          </div>
        </div>
        """
        cards_html.append(card)

    html_body = f"""
    <!DOCTYPE html>
    <html>
    <head>
      <meta charset="utf-8">
      <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #f1f5f9; margin: 0; padding: 20px; }}
        .wrapper {{ max-width: 720px; margin: 0 auto; }}
        .header {{ background: #1e293b; color: #ffffff; padding: 22px 26px; border-radius: 10px 10px 0 0; }}
        .header h1 {{ margin: 0 0 6px 0; font-size: 22px; }}
        .header p {{ margin: 0; font-size: 14px; color: #94a3b8; }}
        .stats {{ background: #0f172a; padding: 12px 26px; color: #e2e8f0; font-size: 13px; display: flex; justify-content: space-between; }}
        .content {{ background: #ffffff; padding: 22px 22px 10px 22px; border-radius: 0 0 10px 10px; border: 1px solid #cbd5e1; border-top: none; }}
        .footer {{ font-size: 12px; color: #64748b; text-align: center; margin-top: 22px; line-height: 1.5; }}
      </style>
    </head>
    <body>
      <div class="wrapper">
        <div class="header">
          <h1>✈️ Vietnam & Asien-Stopover Flug-Alert</h1>
          <p>Multi-City & Gabelflug-Suche &bull; August & September 2027</p>
        </div>
        <div class="stats">
          <span>Gefundene Deals (&le; 800 &euro;): <strong>{len(deals)}</strong></span>
          <span>Bester Preis: <strong style="color: #4ade80;">{cheapest:.2f} &euro;</strong></span>
          <span>Stand: {now_str}</span>
        </div>
        <div class="content">
          {''.join(cards_html)}
        </div>
        <div class="footer">
          Such-Bot für Süddeutschland (STR, MUC, FRA, VIE, SZG, FMM) nach Vietnam (HAN &harr; SGN) &bull; 
          Middle-East-Ausschluss strikt aktiv &bull; Empfänger: {config.smtp_to}
        </div>
      </div>
    </body>
    </html>
    """

    return subject, html_body, text_body
