
import React, { useEffect, useState } from 'react'
import { getCurrentPosition, fetchNearbyHospitals } from '../utils/location'
import { useAuth } from '../context/AuthContext'

const FALLBACK_HOSPITALS = [
  {
    name: 'Dhaka Medical College Hospital',
    address: 'Secretariat Road, Dhaka 1000',
    map: `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent('Dhaka Medical College Hospital Secretariat Road Dhaka Bangladesh')}`,
  },
  {
    name: 'BSMMU (PG Hospital)',
    address: 'Shahbag, Dhaka 1000',
    map: `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent('BSMMU PG Hospital Shahbag Dhaka Bangladesh')}`,
  },
]

function buildFallbackHospitals(district) {
  const cleanDistrict = String(district || '').trim()
  if (cleanDistrict && cleanDistrict.toLowerCase() !== 'dhaka') {
    return [
      {
        name: `Emergency Hospitals in ${cleanDistrict}`,
        address: `Search nearby emergency care in ${cleanDistrict}, Bangladesh`,
        map: `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(`emergency hospital ${cleanDistrict} Bangladesh`)}`,
      },
      ...FALLBACK_HOSPITALS,
    ]
  }
  return FALLBACK_HOSPITALS
}

export default function EmergencyHospitals() {
  const { user } = useAuth()
  const [hospitals, setHospitals] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [usedFallback, setUsedFallback] = useState(false)

  useEffect(() => {
    const fallbacks = buildFallbackHospitals(user?.district)
    getCurrentPosition()
      .then(({ lat, lon }) => fetchNearbyHospitals({ lat, lon }))
      .then((results) => {
        const safe = Array.isArray(results) ? results : []
        const mapped = safe
          .map((h) => {
            const display = String(h?.display_name || '').trim()
            const lat = h?.lat
            const lon = h?.lon
            if (!display || lat == null || lon == null) return null
            return {
              name: display.split(',')[0] || 'Nearby Hospital',
              address: display,
              map: `https://www.google.com/maps/search/?api=1&query=${lat},${lon}`,
            }
          })
          .filter(Boolean)

        setHospitals(mapped.length > 0 ? mapped : fallbacks)
        if (mapped.length === 0) {
          setUsedFallback(true)
        }
        setLoading(false)
      })
      .catch(() => {
        setHospitals(fallbacks)
        setUsedFallback(true)
        setLoading(false)
        setError('Could not get your location. Showing emergency hospital search links.')
      })
  }, [user?.district])

  return (
    <div className="card mt-6 border border-blue-500/20 bg-blue-500/5">
      <h3 className="text-white font-semibold mb-3">Nearby Emergency Hospitals</h3>
      {loading ? (
        <div className="text-theme-muted text-xs">Loading nearby hospitals...</div>
      ) : (
        <ul className="space-y-3">
          {hospitals.map((h, i) => (
            <li key={i} className="flex flex-col md:flex-row md:items-center md:justify-between gap-2 border-b border-slate-700/30 pb-2 last:border-b-0">
              <div>
                <span className="text-white font-medium">{h.name}</span>
                <span className="block text-theme-muted text-xs">{h.address}</span>
              </div>
              <div className="flex gap-2">
                <a href={h.map} target="_blank" rel="noopener noreferrer" className="btn-outline text-xs">Directions</a>
              </div>
            </li>
          ))}
        </ul>
      )}
      {error && (
        <div className="text-red-400 text-xs mt-2">{error}</div>
      )}
      {usedFallback && !error && (
        <div className="text-theme-muted text-xs mt-2">Showing default emergency hospital search links.</div>
      )}
      <p className="text-theme-muted text-xs mt-3">For more, search "hospital" in Google Maps or call 999 for ambulance.</p>
    </div>
  )
}
