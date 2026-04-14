#!/usr/bin/env python3
"""
Sensor Health Monitor - Keeps sensors active and healthy
Monitors all sensors and restarts them if they fail
"""
import threading
import time
import traceback

class SensorHealthMonitor:
    """Monitors sensor health and keeps them active"""
    
    def __init__(self, sensor_manager, logger=None):
        self.sensor_manager = sensor_manager
        self.logger = logger or print
        self._stop_event = threading.Event()
        self._thread = None
        self._health_stats = {
            'pir': {'checks': 0, 'failures': 0, 'last_check': None},
            'ultrasonic': {'checks': 0, 'failures': 0, 'last_check': None},
            'dht': {'checks': 0, 'failures': 0, 'last_check': None},
            'ir_front_left': {'checks': 0, 'failures': 0, 'last_check': None},
            'ir_front_right': {'checks': 0, 'failures': 0, 'last_check': None},
            'ir_cliff': {'checks': 0, 'failures': 0, 'last_check': None},
            'mq2': {'checks': 0, 'failures': 0, 'last_check': None},
            'mq3': {'checks': 0, 'failures': 0, 'last_check': None},
        }
        
    def start(self):
        """Start monitoring sensors"""
        if self._thread is not None:
            return  # Already running
        
        self._log("Sensor health monitor starting...")
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        
    def stop(self):
        """Stop monitoring"""
        if self._thread is None:
            return
        
        self._log("Sensor health monitor stopping...")
        self._stop_event.set()
        self._thread.join(timeout=5)
        self._thread = None
        
    def get_health_report(self):
        """Get health statistics for all sensors"""
        report = []
        for sensor_name, stats in self._health_stats.items():
            if stats['checks'] > 0:
                success_rate = ((stats['checks'] - stats['failures']) / stats['checks']) * 100
                report.append(f"{sensor_name}: {success_rate:.1f}% ({stats['checks']} checks, {stats['failures']} failures)")
        return "\n".join(report) if report else "No health data yet"
        
    def _run(self):
        """Main monitoring loop — parallel sensor checks"""
        from concurrent.futures import ThreadPoolExecutor, as_completed
        while not self._stop_event.is_set():
            try:
                checks = [
                    self._check_pir,
                    self._check_ultrasonic,
                    self._check_dht,
                    self._check_ir_sensors,
                    self._check_mq2,
                    self._check_mq3,
                ]
                with ThreadPoolExecutor(max_workers=5) as pool:
                    futures = {pool.submit(fn): fn.__name__ for fn in checks}
                    for f in as_completed(futures, timeout=4):
                        try:
                            f.result()
                        except Exception as e:
                            self._log(f"Health check {futures[f]} error: {e}")

                # Wait before next cycle
                self._stop_event.wait(timeout=5)

            except Exception as e:
                self._log(f"Health monitor error: {e}")
                self._stop_event.wait(timeout=5)
                
    def _check_pir(self):
        """Check PIR sensor health"""
        sensor_name = 'pir'
        self._health_stats[sensor_name]['checks'] += 1
        self._health_stats[sensor_name]['last_check'] = time.time()
        
        try:
            if not self.sensor_manager.pir_sensor:
                return
                
            # PIR just needs to be monitoring
            if hasattr(self.sensor_manager.pir_sensor, 'is_monitoring'):
                if not self.sensor_manager.pir_sensor.is_monitoring:
                    self._log("[HEALTH] PIR not monitoring, restarting...")
                    self.sensor_manager.pir_sensor.start_monitoring()
                    
        except Exception as e:
            self._health_stats[sensor_name]['failures'] += 1
            self._log(f"[HEALTH] PIR check failed: {e}")
            
    def _check_ultrasonic(self):
        """Check ultrasonic sensor health"""
        sensor_name = 'ultrasonic'
        self._health_stats[sensor_name]['checks'] += 1
        self._health_stats[sensor_name]['last_check'] = time.time()
        
        try:
            if not self.sensor_manager.ultrasonic_sensor:
                return
                
            # Try a reading with single retry
            distance = self.sensor_manager.get_distance(retries=1)
            if distance is None:
                self._health_stats[sensor_name]['failures'] += 1
                # This is normal for ultrasonic - wiring issue
                
        except Exception as e:
            self._health_stats[sensor_name]['failures'] += 1
            self._log(f"[HEALTH] Ultrasonic check failed: {e}")
            
    def _check_dht(self):
        """Check DHT sensor health"""
        sensor_name = 'dht'
        self._health_stats[sensor_name]['checks'] += 1
        self._health_stats[sensor_name]['last_check'] = time.time()
        
        try:
            if not self.sensor_manager.dht_sensor:
                return
                
            # Try a reading with minimal retries (1)
            temp = self.sensor_manager.get_temperature(retries=1)
            if temp is None:
                self._health_stats[sensor_name]['failures'] += 1
                # This is normal for DHT sometimes
                
        except Exception as e:
            self._health_stats[sensor_name]['failures'] += 1
            self._log(f"[HEALTH] DHT check failed: {e}")
            
    def _check_ir_sensors(self):
        """Check IR obstacle and cliff sensors health"""
        for sensor_name in ['ir_front_left', 'ir_front_right', 'ir_cliff']:
            self._health_stats[sensor_name]['checks'] += 1
            self._health_stats[sensor_name]['last_check'] = time.time()
            
            try:
                sensor = getattr(self.sensor_manager, sensor_name, None)
                if not sensor:
                    continue
                    
                # Just try to read status
                _ = sensor.is_blocked()
                
            except Exception as e:
                self._health_stats[sensor_name]['failures'] += 1
                self._log(f"[HEALTH] {sensor_name} check failed: {e}")
                
    def _check_mq2(self):
        """Check MQ-2 smoke sensor health"""
        sensor_name = 'mq2'
        self._health_stats[sensor_name]['checks'] += 1
        self._health_stats[sensor_name]['last_check'] = time.time()
        
        try:
            if not self.sensor_manager.mq2_sensor:
                return
                
            _ = self.sensor_manager.get_smoke_level()
            
        except Exception as e:
            self._health_stats[sensor_name]['failures'] += 1
            self._log(f"[HEALTH] MQ-2 check failed: {e}")

    def _check_mq3(self):
        """Check MQ-3 sensor health"""
        sensor_name = 'mq3'
        self._health_stats[sensor_name]['checks'] += 1
        self._health_stats[sensor_name]['last_check'] = time.time()
        
        try:
            if not self.sensor_manager.mq3_sensor:
                return
                
            # Try a reading
            _ = self.sensor_manager.get_alcohol_level()
            
        except Exception as e:
            self._health_stats[sensor_name]['failures'] += 1
            self._log(f"[HEALTH] MQ-3 check failed: {e}")
            
    def _log(self, message):
        """Log a message"""
        try:
            if callable(self.logger):
                self.logger(f"[SENSOR_HEALTH] {message}\n")
            else:
                print(f"[SENSOR_HEALTH] {message}")
        except:
            print(f"[SENSOR_HEALTH] {message}")

# Global instance
_health_monitor = None

def start_health_monitor(sensor_manager, logger=None):
    """Start the global health monitor"""
    global _health_monitor
    if _health_monitor is None:
        _health_monitor = SensorHealthMonitor(sensor_manager, logger)
        _health_monitor.start()
    return _health_monitor

def stop_health_monitor():
    """Stop the global health monitor"""
    global _health_monitor
    if _health_monitor is not None:
        _health_monitor.stop()
        _health_monitor = None

def get_health_monitor():
    """Get the global health monitor instance"""
    return _health_monitor
